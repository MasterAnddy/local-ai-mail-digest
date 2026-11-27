from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from config import AccountConfig  # noqa: E402
from models import EmailMessage  # noqa: E402
from phishing_detector import PhishingDetector  # noqa: E402
from rules_engine import read_yaml  # noqa: E402


def _rules() -> dict:
    return read_yaml(PROJECT_DIR / "rules.yaml").get("global", {})


def _account() -> AccountConfig:
    return AccountConfig(
        name="main",
        email_address="me@example.com",
        username="me",
        imap_host="imap.example.com",
    )


def _message(**overrides) -> EmailMessage:
    sender = overrides.pop("sender_email", "sender@company.co.jp")
    body = overrides.pop("body_text", "Hello")
    subject = overrides.pop("subject", "Hello")
    links = list(overrides.pop("links", []))
    stamp = datetime.now(timezone.utc)
    payload = dict(
        account_name="main",
        account_email="me@example.com",
        uid="1",
        message_id="<msg-1@local>",
        thread_key="t-1",
        subject=subject,
        normalized_subject=subject,
        sender_name=overrides.pop("sender_name", "Sender"),
        sender_email=sender,
        sender_domain=overrides.pop("sender_domain", sender.split("@")[-1]),
        reply_to=overrides.pop("reply_to", ""),
        to_addresses=["me@example.com"],
        cc_addresses=[],
        sent_at=stamp,
        received_at=stamp,
        body_text=body,
        body_preview=body[:280],
        body_hash="hash-1",
        has_html=bool(links),
        links=links,
        attachments=[],
    )
    payload.update(overrides)
    return EmailMessage(**payload)


def test_external_links_dedupe_by_host_and_cap_at_16() -> None:
    detector = PhishingDetector()
    rules = _rules()
    account = _account()

    same_host_mail = _message(
        sender_email="news@shop.com",
        links=[f"https://click.sendgrid.net/ls/{i}" for i in range(1, 11)],
    )
    same_host_result = detector.assess(same_host_mail, account, rules)
    assert same_host_result.score == 8
    assert same_host_result.risk == "low"
    assert same_host_result.indicators == ["external_link"]

    multi_host_mail = _message(
        sender_email="news@shop.com",
        links=[
            "https://host-one.external.net/a",
            "https://host-one.external.net/b",
            "https://host-two.external.org/c",
            "https://host-three.external.io/d",
        ],
    )
    multi_host_result = detector.assess(multi_host_mail, account, rules)
    assert multi_host_result.score == 16
    assert multi_host_result.risk == "low"
    assert multi_host_result.indicators == ["external_link"]


def test_ip_and_punycode_links_dedupe_by_host_without_external_cap() -> None:
    detector = PhishingDetector()
    rules = _rules()
    account = _account()

    duplicate_ip_mail = _message(
        sender_email="alert@unknown.org",
        links=["http://192.168.4.7/login", "http://192.168.4.7/verify"],
    )
    duplicate_ip_result = detector.assess(duplicate_ip_mail, account, rules)
    assert duplicate_ip_result.score == 30
    assert duplicate_ip_result.risk == "medium"
    assert "ip_link" in duplicate_ip_result.indicators

    two_ip_hosts_mail = _message(
        sender_email="alert@unknown.org",
        links=["http://192.168.4.7/login", "http://10.0.0.8/verify"],
    )
    two_ip_hosts_result = detector.assess(two_ip_hosts_mail, account, rules)
    assert two_ip_hosts_result.score == 60
    assert two_ip_hosts_result.risk == "high"


def test_body_only_brand_mention_without_strong_signal_has_no_mismatch() -> None:
    detector = PhishingDetector()
    rules = _rules()
    account = _account()

    colleague_mail = _message(
        sender_name="Tanaka",
        sender_email="tanaka@company.co.jp",
        subject="Meeting notes",
        body_text="I shared the file on Google Drive, please review today.",
        links=["https://drive.google.com/file/1"],
    )
    result = detector.assess(colleague_mail, account, rules)
    assert "brand_domain_mismatch" not in result.indicators
    assert "external_link" not in result.indicators
    assert result.indicators == ["urgent_language"]
    assert result.score == 12
    assert result.risk == "low"


def test_body_only_brand_mention_with_threat_keywords_fires_mismatch() -> None:
    detector = PhishingDetector()
    rules = _rules()
    account = _account()

    phishing_mail = _message(
        sender_name="Account Team",
        sender_email="alert@notice-center.org",
        subject="Security notice for your account",
        body_text=(
            "We noticed unusual activity on your Microsoft account. "
            "Urgent action required: verify your account now or your account suspended."
        ),
        links=["https://login-check.notice-center-verify.net/session"],
    )
    result = detector.assess(phishing_mail, account, rules)
    assert "brand_domain_mismatch" in result.indicators
    assert "threat_keywords" in result.indicators
    assert "external_link" in result.indicators
    assert result.score == 56
    assert result.risk == "medium"


def test_display_name_brand_mention_from_foreign_domain_fires_mismatch() -> None:
    detector = PhishingDetector()
    rules = _rules()
    account = _account()

    display_name_mail = _message(
        sender_name="PayPal Support",
        sender_email="support@foreign-host.org",
        subject="Account statement",
        body_text="Your monthly summary is ready.",
    )
    result = detector.assess(display_name_mail, account, rules)
    assert "brand_domain_mismatch" in result.indicators
    assert result.score == 18

    sender_addr_mail = _message(
        sender_name="Support Team",
        sender_email="paypal-help@foreign-host.org",
        subject="Account statement",
        body_text="Your monthly summary is ready.",
    )
    addr_result = detector.assess(sender_addr_mail, account, rules)
    assert "brand_domain_mismatch" in addr_result.indicators
    assert addr_result.score == 18
