from __future__ import annotations

import copy
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from config import AccountConfig
from models import ClassificationResult, EmailMessage, PhishingAssessment, RuleHit


@lru_cache(maxsize=4096)
def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    """Compile one keyword into a matcher.

    ASCII keywords get word boundaries so that "sale" stops matching "sales@"
    and "wholesale", and "like" stops matching "unlikely". CJK keywords have no
    word boundaries to anchor to, so they stay plain substring matches.
    """
    escaped = re.escape(keyword)
    if keyword.isascii():
        prefix = r"\b" if (keyword[:1].isalnum() or keyword[:1] == "_") else ""
        suffix = r"\b" if (keyword[-1:].isalnum() or keyword[-1:] == "_") else ""
        escaped = f"{prefix}{escaped}{suffix}"
    return re.compile(escaped, flags=re.IGNORECASE)


def keyword_matches(keyword: str, text: str) -> bool:
    keyword = (keyword or "").strip()
    if not keyword:
        return False
    return _keyword_pattern(keyword).search(text) is not None


def summarise_matches(matched: list[str], limit: int = 3) -> str:
    if len(matched) <= limit:
        return "、".join(matched)
    return "、".join(matched[:limit]) + f" 等 {len(matched)} 个"


def group_weight(base_weight: float, hit_count: int, mode: str, step: float, cap: float) -> float:
    """How much a keyword group contributes when it matched `hit_count` times.

    The original engine added the full weight per matched keyword, so the NUMBER
    of matches outweighed their importance: a promotional mail stacked -124 of
    penalties and swamped a +18 VIP bonus, while an interview mail matching both
    "面试" and "面试邀请" counted its single signal twice.

    Default is diminishing returns: the first match is worth the full weight,
    further matches in the same group add `step` of it, and the group total is
    capped at `cap` times the base weight. Extra evidence still counts, but it
    cannot dominate.
    """
    if hit_count <= 0:
        return 0.0
    if mode == "sum":
        return base_weight * hit_count
    if mode == "group_max":
        return base_weight
    multiplier = min(cap, 1.0 + (hit_count - 1) * step)
    return base_weight * multiplier


def read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    return payload or {}


def write_yaml(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def deep_merge_dict(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(left)
    for key, value in right.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = deep_merge_dict(merged[key], value)
        elif key in merged and isinstance(merged[key], list) and isinstance(value, list):
            merged[key] = list(dict.fromkeys([*merged[key], *value]))
        else:
            merged[key] = copy.deepcopy(value)
    return merged


VALID_LIST_RULE_NAMES = frozenset(
    {
        "vip_senders",
        "vip_domains",
        "whitelist_senders",
        "whitelist_domains",
        "blacklist_senders",
        "blacklist_domains",
    }
)


class RulesEngine:
    def __init__(self, rules_path: Path, generated_rules_path: Path) -> None:
        self.rules_path = rules_path
        self.generated_rules_path = generated_rules_path
        self.rules = self.reload()

    def reload(self) -> dict[str, Any]:
        base = read_yaml(self.rules_path)
        generated = read_yaml(self.generated_rules_path)
        self.rules = deep_merge_dict(base, generated)
        return self.rules

    def read_documents(self) -> tuple[dict[str, Any], dict[str, Any]]:
        return read_yaml(self.rules_path), read_yaml(self.generated_rules_path)

    def append_list_rule(self, list_name: str, value: str, scope: str = "global", account_name: str | None = None) -> None:
        if list_name not in VALID_LIST_RULE_NAMES:
            raise ValueError(f"无效的规则列表: {list_name}")
        cleaned_value = (value or "").strip()
        if not cleaned_value:
            raise ValueError("规则值不能为空")
        cleaned_account = (account_name or "").strip()
        if scope == "account" and not cleaned_account:
            raise ValueError("account scope 需要 account_name")
        payload = read_yaml(self.generated_rules_path)
        if scope == "account":
            target = payload.setdefault("account_overrides", {}).setdefault(cleaned_account, {})
        else:
            target = payload.setdefault("global", {})
        values = target.setdefault(list_name, [])
        if cleaned_value not in values:
            values.append(cleaned_value)
        write_yaml(self.generated_rules_path, payload)
        self.reload()

    def merge_for_account(self, account: AccountConfig) -> dict[str, Any]:
        merged = copy.deepcopy(self.rules.get("global", {}))
        overrides = self.rules.get("account_overrides", {}).get(account.name, {})
        merged = deep_merge_dict(merged, overrides)
        merged["scoring"] = deep_merge_dict(self.rules.get("scoring", {}), merged.get("scoring", {}))

        merged["vip_senders"] = list(dict.fromkeys([*(merged.get("vip_senders", []) or []), *account.vip_senders]))
        merged["vip_domains"] = list(dict.fromkeys([*(merged.get("vip_domains", []) or []), *account.vip_domains]))
        merged["whitelist_senders"] = list(dict.fromkeys([*(merged.get("whitelist_senders", []) or []), *account.whitelist_senders]))
        merged["whitelist_domains"] = list(dict.fromkeys([*(merged.get("whitelist_domains", []) or []), *account.whitelist_domains]))
        merged["blacklist_senders"] = list(dict.fromkeys([*(merged.get("blacklist_senders", []) or []), *account.blacklist_senders]))
        merged["blacklist_domains"] = list(dict.fromkeys([*(merged.get("blacklist_domains", []) or []), *account.blacklist_domains]))
        return merged

    def classify(
        self,
        email_message: EmailMessage,
        account: AccountConfig,
        phishing: PhishingAssessment,
        rules: dict[str, Any] | None = None,
    ) -> ClassificationResult:
        if rules is None:
            rules = self.merge_for_account(account)
        scoring = rules.get("scoring", {})
        score = int(scoring.get("base_score", 50))
        hits: list[RuleHit] = []
        tags: list[str] = []

        text = email_message.classification_text()
        keyword_mode = str(scoring.get("keyword_scoring_mode", "diminishing")).lower()
        keyword_repeat_step = float(scoring.get("keyword_repeat_step", 0.5))
        keyword_group_cap = float(scoring.get("keyword_group_cap", 2.0))
        sender = (email_message.sender_email or "").lower()
        sender_domain = (email_message.sender_domain or "").lower()

        def add_hit(hit_type: str, hit_value: str, weight: float, reason: str, tag: str | None = None) -> None:
            nonlocal score
            score += int(round(weight))
            hits.append(RuleHit(hit_type=hit_type, hit_value=hit_value, weight=weight, reason=reason))
            if tag and tag not in tags:
                tags.append(tag)

        def sender_match(values: list[str]) -> str | None:
            for item in values:
                lowered = item.lower()
                if sender == lowered:
                    return lowered
            return None

        def domain_match(values: list[str]) -> str | None:
            for item in values:
                lowered = item.lower()
                if sender_domain == lowered or sender_domain.endswith(f".{lowered}"):
                    return lowered
            return None

        if matched := sender_match(rules.get("vip_senders", [])):
            add_hit("vip_sender", matched, scoring.get("vip_bonus", 18), "发件人命中 VIP 发件人", "VIP")
        if matched := domain_match(rules.get("vip_domains", [])):
            add_hit("vip_domain", matched, scoring.get("vip_bonus", 18), "发件域名命中 VIP 域名", "VIP")
        if matched := sender_match(rules.get("whitelist_senders", [])):
            add_hit("whitelist_sender", matched, scoring.get("whitelist_bonus", 12), "发件人命中白名单", "通知")
        if matched := domain_match(rules.get("whitelist_domains", [])):
            add_hit("whitelist_domain", matched, scoring.get("whitelist_bonus", 10), "发件域名命中白名单", "通知")
        if matched := sender_match(rules.get("blacklist_senders", [])):
            add_hit("blacklist_sender", matched, scoring.get("blacklist_penalty", -18), "发件人命中黑名单", "广告")
        if matched := domain_match(rules.get("blacklist_domains", [])):
            add_hit("blacklist_domain", matched, scoring.get("blacklist_penalty", -18), "发件域名命中黑名单", "广告")

        for sender_key, weight in (rules.get("sender_weights", {}) or {}).items():
            if sender_key.lower() in sender:
                add_hit("sender_weight", sender_key, float(weight), f"发件人命中权重规则 {sender_key}", "工作")

        for domain_key, weight in (rules.get("domain_weights", {}) or {}).items():
            lowered = domain_key.lower()
            if sender_domain == lowered or sender_domain.endswith(f".{lowered}"):
                add_hit("domain_weight", lowered, float(weight), f"发件域名命中权重规则 {domain_key}", "工作")

        keyword_groups = {
            "job_keywords": ("求职", scoring.get("job_bonus", 16)),
            "urgent_keywords": ("紧急", scoring.get("urgent_keyword_bonus", 18)),
            "payment_keywords": ("付款", scoring.get("payment_bonus", 16)),
            "security_keywords": ("系统", scoring.get("security_bonus", 17)),
            "contract_keywords": ("合同", scoring.get("contract_bonus", 16)),
            "schedule_keywords": ("日程", scoring.get("schedule_bonus", 10)),
            "work_keywords": ("工作", scoring.get("work_bonus", 8)),
            "notification_keywords": ("通知", scoring.get("notification_bonus", 6)),
            "advertising_keywords": ("广告", scoring.get("advertising_penalty", -22)),
            "newsletter_keywords": ("广告", scoring.get("newsletter_penalty", -16)),
            "social_keywords": ("社交", scoring.get("social_penalty", -8)),
        }

        # Each keyword group scores at most once. Summing every hit made the
        # NUMBER of matched keywords outweigh their importance: a promotional
        # mail could stack -124 of penalties and swamp a +18 VIP bonus, while an
        # interview mail matching both "面试" and "面试邀请" double counted.
        # Set scoring.keyword_scoring_mode to "sum" to restore the old behaviour.
        for group_name, (tag, default_weight) in keyword_groups.items():
            matched = [
                str(keyword)
                for keyword in (rules.get(group_name) or [])
                if keyword_matches(str(keyword), text)
            ]
            if not matched:
                continue
            if keyword_mode == "sum":
                for keyword in matched:
                    add_hit("keyword", keyword, default_weight, f"命中关键词 {keyword}", tag)
                continue
            label = summarise_matches(matched)
            weight = group_weight(
                float(default_weight), len(matched), keyword_mode, keyword_repeat_step, keyword_group_cap
            )
            add_hit("keyword", label, weight, f"命中关键词 {label}", tag)

        learned_hits = [
            (str(keyword), float(weight))
            for keyword, weight in (rules.get("keyword_weights", {}) or {}).items()
            if keyword_matches(str(keyword), text)
        ]
        if learned_hits:
            if keyword_mode == "sum":
                for keyword, weight in learned_hits:
                    add_hit("generated_keyword", keyword, weight, f"命中学习得到的关键词 {keyword}", "通知")
            else:
                # Split positive and negative learned keywords so negative hits
                # never inflate the multiplier of a larger positive hit (or vice versa).
                positive_hits = [item for item in learned_hits if item[1] > 0]
                negative_hits = [item for item in learned_hits if item[1] < 0]
                for sign_group in (positive_hits, negative_hits):
                    if not sign_group:
                        continue
                    keyword, base = max(sign_group, key=lambda item: abs(item[1]))
                    weight = group_weight(
                        base, len(sign_group), keyword_mode, keyword_repeat_step, keyword_group_cap
                    )
                    suffix = f"（本组共 {len(sign_group)} 个命中）" if len(sign_group) > 1 else ""
                    add_hit("generated_keyword", keyword, weight, f"命中学习得到的关键词 {keyword}{suffix}", "通知")

        for pattern in rules.get("deadline_patterns", []) or []:
            if re.search(pattern, email_message.searchable_text(), flags=re.IGNORECASE):
                add_hit("deadline", pattern, scoring.get("deadline_bonus", 15), "邮件中出现明确截止时间或尽快处理提示", "通知")
                break

        if email_message.attachments:
            add_hit("attachment", "has_attachment", scoring.get("attachment_bonus", 4), "邮件带有附件", "通知")

        if phishing.risk == "high":
            add_hit("phishing", "high", scoring.get("phishing_high_bonus", 14), "存在高风险钓鱼特征，需要人工核对", "系统")
        elif phishing.risk == "medium":
            add_hit("phishing", "medium", scoring.get("phishing_medium_bonus", 7), "存在中等钓鱼风险信号", "系统")

        score = max(0, min(score, 100))
        p1_threshold = int(scoring.get("p1_threshold", 75))
        p2_threshold = int(scoring.get("p2_threshold", 45))

        if score >= p1_threshold:
            level = "P1"
        elif score >= p2_threshold:
            level = "P2"
        else:
            level = "P3"

        if ("求职" in tags or "VIP" in tags or phishing.risk == "high") and level == "P3":
            level = "P2"
            score = max(score, p2_threshold)

        action_map = {"P1": "立即处理", "P2": "今天查看", "P3": "可以忽略"}
        ordered_hits = sorted(hits, key=lambda item: item.weight, reverse=(level != "P3"))
        chosen_reasons = [hit.reason for hit in ordered_hits if (hit.weight >= 0 if level != "P3" else hit.weight < 0)]
        chosen_reasons = chosen_reasons[:3] or [hit.reason for hit in ordered_hits[:2]]
        if not chosen_reasons:
            chosen_reasons = ["邮件信息有限，按保守策略暂列为普通通知"]

        reason = "；".join(chosen_reasons)
        if phishing.risk != "low" and all("钓鱼" not in item for item in chosen_reasons):
            reason = f"{reason}；另有{phishing.risk}级钓鱼风险信号"

        return ClassificationResult(
            importance_level=level,
            score=score,
            reason=reason,
            action_suggestion=action_map[level],
            phishing_risk=phishing.risk,
            category_tags=list(dict.fromkeys(tags or ["通知"])),
            phishing_reasons=phishing.reasons,
            rule_hits=hits,
            source="rules",
        )

