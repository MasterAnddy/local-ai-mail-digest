from __future__ import annotations

import json
import logging
import re
from typing import Any

from config import AccountConfig
from model_router import ModelRouter
from models import ClassificationResult, EmailMessage, PhishingAssessment
from phishing_detector import PhishingDetector
from prompts import CLASSIFICATION_SYSTEM_PROMPT, build_classification_user_prompt
from rules_engine import RulesEngine

LOGGER = logging.getLogger(__name__)

RISK_ORDER = {"low": 0, "medium": 1, "high": 2}
LEVEL_ORDER = {"P3": 0, "P2": 1, "P1": 2}


class EmailClassifier:
    def __init__(self, rules_engine: RulesEngine, model_router: ModelRouter) -> None:
        self.rules_engine = rules_engine
        self.model_router = model_router
        self.phishing_detector = PhishingDetector()

    def classify(self, email_message: EmailMessage, account: AccountConfig) -> ClassificationResult:
        LOGGER.info(
            "开始分类: %s | from=%s | account=%s",
            email_message.subject[:80],
            email_message.sender_email,
            account.name,
        )
        effective_rules = self.rules_engine.merge_for_account(account)
        phishing = self.phishing_detector.assess(email_message, account, effective_rules)
        rule_result = self.rules_engine.classify(email_message, account, phishing, rules=effective_rules)
        vip_matches = self._collect_vip_matches(account, effective_rules, email_message)
        LOGGER.debug(
            "规则初判: level=%s score=%s phishing=%s tags=%s vip=%s",
            rule_result.importance_level,
            rule_result.score,
            phishing.risk,
            ",".join(rule_result.category_tags),
            ",".join(vip_matches),
        )

        model_reply = self.model_router.infer(
            [
                {"role": "system", "content": CLASSIFICATION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": build_classification_user_prompt(
                        email_message=email_message,
                        account=account,
                        baseline=rule_result,
                        phishing=phishing,
                        vip_matched=vip_matches,
                    ),
                },
            ]
        )
        if not model_reply:
            LOGGER.info(
                "模型不可用，使用规则结果: %s -> %s (%s)",
                email_message.subject[:60],
                rule_result.importance_level,
                rule_result.phishing_risk,
            )
            return rule_result

        try:
            ai_payload = self._parse_model_payload(model_reply["content"])
            ai_result = self._payload_to_result(ai_payload, phishing)
            merged = self._merge_results(rule_result, ai_result, phishing, model_reply)
            LOGGER.info(
                "模型分类完成: %s -> %s (%s, score=%s, model=%s, latency=%ss)",
                email_message.subject[:60],
                merged.importance_level,
                merged.phishing_risk,
                merged.score,
                model_reply["model"],
                model_reply.get("latency_seconds", "?"),
            )
            return merged
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("模型输出解析失败，回退到规则结果: %s", exc)
            return rule_result

    def classify_rules_only(self, email_message: EmailMessage, account: AccountConfig) -> ClassificationResult:
        """Deterministic classification with no model call.

        This is what the evaluation harness uses by default: replaying hundreds
        of emails through a local 27B model is slow and non-reproducible, and
        the rule layer is what actually decides most outcomes anyway.
        """
        effective_rules = self.rules_engine.merge_for_account(account)
        phishing = self.phishing_detector.assess(email_message, account, effective_rules)
        return self.rules_engine.classify(email_message, account, phishing, rules=effective_rules)

    @staticmethod
    def _collect_vip_matches(account: AccountConfig, rules: dict[str, Any], email_message: EmailMessage) -> list[str]:
        matches: list[str] = []
        sender = email_message.sender_email.lower()
        domain = email_message.sender_domain.lower()
        for candidate in [*account.vip_senders, *(rules.get("vip_senders", []) or [])]:
            if sender == candidate.lower():
                matches.append(f"VIP 发件人 {candidate}")
        for candidate in [*account.vip_domains, *(rules.get("vip_domains", []) or [])]:
            lowered = candidate.lower()
            if domain == lowered or domain.endswith(f".{lowered}"):
                matches.append(f"VIP 域名 {candidate}")
        return list(dict.fromkeys(matches))

    @staticmethod
    def _extract_json_blob(raw_text: str) -> str:
        match = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
        if not match:
            raise ValueError("未找到 JSON 对象")
        return match.group(0)

    def _parse_model_payload(self, raw_text: str) -> dict[str, Any]:
        payload = json.loads(self._extract_json_blob(raw_text))
        if payload.get("importance_level") not in {"P1", "P2", "P3"}:
            raise ValueError("importance_level 非法")
        if payload.get("phishing_risk") not in {"low", "medium", "high"}:
            raise ValueError("phishing_risk 非法")
        if payload.get("action_suggestion") not in {"立即处理", "今天查看", "可以忽略"}:
            payload["action_suggestion"] = {"P1": "立即处理", "P2": "今天查看", "P3": "可以忽略"}[payload["importance_level"]]
        tags = payload.get("category_tags", [])
        if isinstance(tags, str):
            payload["category_tags"] = [item.strip() for item in re.split(r"[,，/]", tags) if item.strip()]
        elif not isinstance(tags, list):
            payload["category_tags"] = []
        payload["score"] = max(0, min(int(payload.get("score", 50)), 100))
        payload["reason"] = str(payload.get("reason", "")).strip() or "模型未给出明确原因，保留规则解释"
        return payload

    @staticmethod
    def _payload_to_result(payload: dict[str, Any], phishing: PhishingAssessment) -> ClassificationResult:
        return ClassificationResult(
            importance_level=payload["importance_level"],
            score=payload["score"],
            reason=payload["reason"],
            action_suggestion=payload["action_suggestion"],
            phishing_risk=payload["phishing_risk"],
            category_tags=list(dict.fromkeys(payload.get("category_tags", []))),
            phishing_reasons=phishing.reasons,
            source="ollama",
            raw_model_output=payload,
        )

    def _merge_results(
        self,
        rule_result: ClassificationResult,
        ai_result: ClassificationResult,
        phishing: PhishingAssessment,
        model_reply: dict[str, Any],
    ) -> ClassificationResult:
        importance_level = ai_result.importance_level
        if LEVEL_ORDER[importance_level] < LEVEL_ORDER[rule_result.importance_level] - 1:
            importance_level = "P2"
        if ("求职" in rule_result.category_tags or "VIP" in rule_result.category_tags or phishing.risk == "high") and importance_level == "P3":
            importance_level = "P2"

        score = round((ai_result.score * 0.65) + (rule_result.score * 0.35))
        if importance_level == "P1":
            score = max(score, 75)
        elif importance_level == "P2":
            score = min(max(score, 45), 74)
        else:
            score = min(score, 44)

        phishing_risk = max(ai_result.phishing_risk, phishing.risk, key=lambda item: RISK_ORDER[item])
        reason = ai_result.reason or rule_result.reason
        if importance_level != ai_result.importance_level:
            reason = f"{reason}；因规则命中高优先级信号，按保守策略上调"

        tags = list(dict.fromkeys([*rule_result.category_tags, *ai_result.category_tags]))
        return ClassificationResult(
            importance_level=importance_level,
            score=score,
            reason=reason,
            action_suggestion={"P1": "立即处理", "P2": "今天查看", "P3": "可以忽略"}[importance_level],
            phishing_risk=phishing_risk,
            category_tags=tags,
            phishing_reasons=phishing.reasons,
            rule_hits=rule_result.rule_hits,
            source=f"ollama:{model_reply['model']}",
            model_name=model_reply["model"],
            raw_model_output=ai_result.raw_model_output,
            confidence=0.72 if importance_level == ai_result.importance_level else 0.62,
        )
