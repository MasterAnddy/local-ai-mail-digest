from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from rules_engine import RulesEngine, read_yaml, write_yaml
from storage import Storage

STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "your",
    "邮件",
    "通知",
    "确认",
    "回复",
    "关于",
    "please",
    "re",
    "fw",
    "fwd",
}


class WeeklyLearningEngine:
    def __init__(self, storage: Storage, rules_engine: RulesEngine) -> None:
        self.storage = storage
        self.rules_engine = rules_engine

    def generate_suggestions(self, days: int = 7, auto_apply: bool = False) -> list[dict[str, Any]]:
        corrections = self.storage.list_corrections_for_learning(days=days)
        if not corrections:
            return []

        sender_scores: dict[str, float] = defaultdict(float)
        domain_scores: dict[str, float] = defaultdict(float)
        keyword_scores: dict[str, float] = defaultdict(float)
        keyword_evidence: dict[str, int] = defaultdict(int)
        sender_evidence: dict[str, int] = defaultdict(int)
        domain_evidence: dict[str, int] = defaultdict(int)

        for item in corrections:
            delta = self._priority_index(item["corrected_importance_level"]) - self._priority_index(item["original_importance_level"])
            if delta == 0:
                continue
            sender = (item["sender_email"] or "").lower()
            domain = (item["sender_domain"] or "").lower()
            if sender:
                sender_scores[sender] += delta
                sender_evidence[sender] += 1
            if domain:
                domain_scores[domain] += delta
                domain_evidence[domain] += 1

            text = " ".join([item.get("subject") or "", item.get("normalized_subject") or "", item.get("body_preview") or ""])
            for keyword in self._extract_keywords(text):
                keyword_scores[keyword] += delta
                keyword_evidence[keyword] += 1

        suggestions: list[dict[str, Any]] = []
        suggestions.extend(self._build_sender_suggestions(sender_scores, sender_evidence))
        suggestions.extend(self._build_domain_suggestions(domain_scores, domain_evidence))
        suggestions.extend(self._build_keyword_suggestions(keyword_scores, keyword_evidence))
        suggestions = sorted(suggestions, key=lambda item: (abs(item.get("signal", 0)), item.get("evidence_count", 0)), reverse=True)[:15]

        window_end = datetime.now(timezone.utc)
        window_start = window_end - timedelta(days=days)
        status = "applied" if auto_apply and suggestions else "pending"
        if suggestions:
            self.storage.replace_learned_rules(suggestions, window_start, window_end, status)
            if auto_apply:
                self.apply_suggestions(suggestions)
        return suggestions

    def apply_suggestions(self, suggestions: list[dict[str, Any]]) -> None:
        payload = read_yaml(self.rules_engine.generated_rules_path)
        global_rules = payload.setdefault("global", {})
        sender_weights = global_rules.setdefault("sender_weights", {})
        domain_weights = global_rules.setdefault("domain_weights", {})
        keyword_weights = global_rules.setdefault("keyword_weights", {})
        vip_senders = global_rules.setdefault("vip_senders", [])
        blacklist_domains = global_rules.setdefault("blacklist_domains", [])

        for item in suggestions:
            rule_type = item["rule_type"]
            target = item["target"]
            weight = item.get("suggested_weight")
            if rule_type == "sender_weight" and weight is not None:
                sender_weights[target] = weight
            elif rule_type == "domain_weight" and weight is not None:
                domain_weights[target] = weight
            elif rule_type == "keyword_weight" and weight is not None:
                keyword_weights[target] = weight
            elif rule_type == "vip_sender":
                if target not in vip_senders:
                    vip_senders.append(target)
            elif rule_type == "blacklist_domain":
                if target not in blacklist_domains:
                    blacklist_domains.append(target)

        write_yaml(self.rules_engine.generated_rules_path, payload)
        self.rules_engine.reload()

    @staticmethod
    def _priority_index(level: str) -> int:
        return {"P3": 0, "P2": 1, "P1": 2}.get(level, 0)

    def _extract_keywords(self, text: str) -> list[str]:
        lowered = text.lower()
        effective_rules = self.rules_engine.rules.get("global", {})
        known_keywords = set()
        for key, values in effective_rules.items():
            if key.endswith("_keywords") and isinstance(values, list):
                known_keywords.update(str(item).lower() for item in values)
        hits = {keyword for keyword in known_keywords if keyword and keyword in lowered}
        ascii_words = set(re.findall(r"[a-zA-Z][a-zA-Z0-9_-]{3,}", lowered))
        chinese_words = set(re.findall(r"[\u4e00-\u9fff]{2,6}", text))
        tokens = [*sorted(hits), *sorted((ascii_words | chinese_words) - hits)]
        cleaned = [token for token in tokens if token not in STOPWORDS and len(token) >= 2]
        return cleaned[:12]

    def _build_sender_suggestions(self, scores: dict[str, float], evidence: dict[str, int]) -> list[dict[str, Any]]:
        suggestions: list[dict[str, Any]] = []
        for sender, signal in scores.items():
            weight = int(math.copysign(min(14, 6 + abs(signal) * 2), signal))
            if signal >= 2 and evidence[sender] >= 2:
                suggestions.append(
                    {
                        "rule_type": "vip_sender",
                        "target": sender,
                        "suggested_weight": weight,
                        "evidence_count": evidence[sender],
                        "signal": signal,
                        "reason": f"该发件人最近多次被你手动上调，建议升级为 VIP 发件人",
                    }
                )
            else:
                suggestions.append(
                    {
                        "rule_type": "sender_weight",
                        "target": sender,
                        "suggested_weight": weight,
                        "evidence_count": evidence[sender],
                        "signal": signal,
                        "reason": "根据手动修正频次，建议调整该发件人的分类权重",
                    }
                )
        return suggestions

    def _build_domain_suggestions(self, scores: dict[str, float], evidence: dict[str, int]) -> list[dict[str, Any]]:
        suggestions: list[dict[str, Any]] = []
        for domain, signal in scores.items():
            weight = int(math.copysign(min(12, 4 + abs(signal) * 2), signal))
            if signal <= -2 and evidence[domain] >= 2:
                suggestions.append(
                    {
                        "rule_type": "blacklist_domain",
                        "target": domain,
                        "suggested_weight": weight,
                        "evidence_count": evidence[domain],
                        "signal": signal,
                        "reason": "该域名对应邮件经常被下调，建议加入黑名单或降低优先级",
                    }
                )
            else:
                suggestions.append(
                    {
                        "rule_type": "domain_weight",
                        "target": domain,
                        "suggested_weight": weight,
                        "evidence_count": evidence[domain],
                        "signal": signal,
                        "reason": "根据手动修正频次，建议调整该域名的分类权重",
                    }
                )
        return suggestions

    def _build_keyword_suggestions(self, scores: dict[str, float], evidence: dict[str, int]) -> list[dict[str, Any]]:
        suggestions: list[dict[str, Any]] = []
        for keyword, signal in scores.items():
            if evidence[keyword] < 1:
                continue
            weight = int(math.copysign(min(10, 3 + abs(signal) * 2), signal))
            suggestions.append(
                {
                    "rule_type": "keyword_weight",
                    "target": keyword,
                    "suggested_weight": weight,
                    "evidence_count": evidence[keyword],
                    "signal": signal,
                    "reason": "该关键词在你的手动修正中反复出现，建议调整规则权重",
                }
            )
        return suggestions

