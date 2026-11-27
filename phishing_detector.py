from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

from config import AccountConfig
from models import EmailMessage, PhishingAssessment


EXTERNAL_LINK_WEIGHT = 8
EXTERNAL_LINK_CAP = 16
STRONG_BRAND_SIGNALS = frozenset(
    {
        "threat_keywords",
        "payment_threat",
        "ip_link",
        "punycode_sender",
        "punycode_link",
        "suspicious_attachment",
        "reply_to_mismatch",
    }
)
_LEET_TRANSLATION = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s"})


def _domain_matches(candidate: str, expected: str) -> bool:
    candidate = candidate.lower().strip()
    expected = expected.lower().strip()
    if not candidate or not expected:
        return False
    return candidate == expected or candidate.endswith(f".{expected}")


def _host_imitates_brand(host: str, brand: str, official_domains: list[str]) -> bool:
    """True when `host` contains or leetspeak-imitates `brand` without being an official domain."""
    if not host or not brand:
        return False
    if any(_domain_matches(host, domain) for domain in official_domains):
        return False
    return (
        brand in host
        or brand in host.translate(_LEET_TRANSLATION)
        or brand in host.replace("1", "i")
    )


class PhishingDetector:
    """Explainable phishing heuristics with zero-cost local execution."""

    def assess(self, email_message: EmailMessage, account: AccountConfig, rules: dict) -> PhishingAssessment:
        score = 0
        reasons: list[str] = []
        indicators: list[str] = []

        text = email_message.searchable_text().lower()
        display_name = (email_message.sender_name or "").lower()
        sender_email = (email_message.sender_email or "").lower()
        sender_domain = (email_message.sender_domain or "").lower()
        content_text = "\n".join(
            [
                email_message.subject or "",
                email_message.body_preview or "",
                email_message.body_text or "",
            ]
        ).lower()
        reply_to = (email_message.reply_to or "").lower()
        reply_to_domain = reply_to.split("@")[-1] if "@" in reply_to else ""
        safe_domains = {
            item.lower()
            for item in (
                account.vip_domains
                + account.whitelist_domains
                + rules.get("vip_domains", [])
                + rules.get("whitelist_domains", [])
            )
        }

        suspicious_keywords = [item.lower() for item in rules.get("suspicious_keywords", [])]
        urgency_keywords = [item.lower() for item in rules.get("urgency_keywords", [])]
        attachment_exts = {item.lower() for item in rules.get("suspicious_attachment_extensions", [])}
        brand_domains = {
            key.lower(): [domain.lower() for domain in value]
            for key, value in (rules.get("brand_domains", {}) or {}).items()
        }
        mentioned_brand_domains = {
            domain
            for brand, domains in brand_domains.items()
            if brand in text
            for domain in domains
        }

        if reply_to_domain and sender_domain and reply_to_domain != sender_domain:
            score += 18
            indicators.append("reply_to_mismatch")
            reasons.append("Reply-To 域名与发件域名不一致")

        if sender_domain and (sender_domain.startswith("xn--") or ".xn--" in sender_domain):
            score += 20
            indicators.append("punycode_sender")
            reasons.append("发件域名包含疑似伪装字符")

        # Deduplicate links by host so tracking-heavy newsletters do not stack
        # +8 per link into high risk, while keeping ip_link / punycode_link
        # uncapped per distinct host.
        link_hosts: list[str] = []
        seen_link_hosts: set[str] = set()
        external_link_points = 0
        for link in email_message.links:
            parsed = urlparse(link)
            host = (parsed.hostname or "").lower()
            if not host or host in seen_link_hosts:
                continue
            seen_link_hosts.add(host)
            link_hosts.append(host)
            if host.startswith("xn--") or ".xn--" in host:
                score += 20
                indicators.append("punycode_link")
                reasons.append("链接域名包含疑似伪装字符")
            try:
                ipaddress.ip_address(host)
                score += 22
                indicators.append("ip_link")
                reasons.append("邮件中包含直接 IP 链接")
            except ValueError:
                pass
            is_safe_host = host in safe_domains or any(_domain_matches(host, domain) for domain in safe_domains)
            is_mentioned_brand_host = any(_domain_matches(host, domain) for domain in mentioned_brand_domains)
            if (
                sender_domain
                and not _domain_matches(host, sender_domain)
                and not is_safe_host
                and not is_mentioned_brand_host
            ):
                if external_link_points < EXTERNAL_LINK_CAP:
                    added = min(EXTERNAL_LINK_WEIGHT, EXTERNAL_LINK_CAP - external_link_points)
                    score += added
                    external_link_points += added
                indicators.append("external_link")
                reasons.append(f"正文链接跳转到非发件域名 {host}")

        if sum(1 for word in suspicious_keywords if word in text) >= 2:
            score += 18
            indicators.append("threat_keywords")
            reasons.append("正文出现账号冻结、验证或付款威胁等措辞")

        if any(word in text for word in urgency_keywords):
            score += 12
            indicators.append("urgent_language")
            reasons.append("正文使用了明显的紧急催促措辞")

        for attachment in email_message.attachments:
            if attachment.extension.lower() in attachment_exts:
                score += 22
                indicators.append("suspicious_attachment")
                reasons.append(f"存在可疑附件类型 {attachment.extension}")
                break

        if sender_domain and sender_domain not in safe_domains and any(token in text for token in ["账户冻结", "账号冻结", "立即支付", "付款失败"]):
            score += 10
            indicators.append("payment_threat")
            reasons.append("非可信域名同时出现付款或冻结威胁")

        # Fire brand_domain_mismatch unconditionally when the brand appears in
        # the display name or sender address; when it only appears in the
        # subject/body, require a strong phishing signal (not plain urgency).
        has_strong_signal = any(item in STRONG_BRAND_SIGNALS for item in indicators)
        for brand, domains in brand_domains.items():
            if not sender_domain or any(_domain_matches(sender_domain, domain) for domain in domains):
                continue
            brand_in_sender = brand in display_name or brand in sender_email
            brand_in_content = brand in content_text
            if not brand_in_sender and not brand_in_content:
                continue
            imitating_link = any(_host_imitates_brand(host, brand, domains) for host in link_hosts)
            if brand_in_sender or has_strong_signal or imitating_link:
                score += 18
                indicators.append("brand_domain_mismatch")
                reasons.append(f"显示名或正文提到 {brand}，但发件域名不匹配")
                break

        if score >= 60:
            risk = "high"
        elif score >= 30:
            risk = "medium"
        else:
            risk = "low"

        unique_reasons = list(dict.fromkeys(reasons))
        unique_indicators = list(dict.fromkeys(indicators))
        return PhishingAssessment(risk=risk, score=min(score, 100), reasons=unique_reasons, indicators=unique_indicators)

