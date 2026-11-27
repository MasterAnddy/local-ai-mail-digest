from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from config import AccountConfig
from models import EmailMessage, PhishingAssessment
from rules_engine import RulesEngine


def build_account() -> AccountConfig:
    return AccountConfig(
        name="promo_box",
        email_address="me@example.com",
        username="me@example.com",
        imap_host="imap.example.com",
        password="secret",
        blacklist_domains=["newsletter.example.com"],
    )


def build_email() -> EmailMessage:
    return EmailMessage(
        account_name="promo_box",
        account_email="me@example.com",
        uid="2",
        message_id="<promo-1@example.com>",
        thread_key="thread-promo",
        subject="Big Sale - unsubscribe anytime",
        normalized_subject="Big Sale - unsubscribe anytime",
        sender_name="Promo Team",
        sender_email="deals@newsletter.example.com",
        sender_domain="newsletter.example.com",
        reply_to="deals@newsletter.example.com",
        to_addresses=["me@example.com"],
        cc_addresses=[],
        sent_at=datetime.now(timezone.utc),
        received_at=datetime.now(timezone.utc),
        body_text="Huge discount promo. Click now to unsubscribe or buy today.",
        body_preview="Huge discount promo.",
        body_hash="promo123",
        links=["https://newsletter.example.com/deals"],
        attachments=[],
    )


def test_rules_engine_fallback_marks_promotional_mail_as_p3(tmp_path: Path) -> None:
    generated = tmp_path / "rules.generated.yaml"
    generated.write_text("global:\n  keyword_weights: {}\naccount_overrides: {}\n", encoding="utf-8")
    engine = RulesEngine(Path(__file__).resolve().parents[1] / "rules.yaml", generated)
    result = engine.classify(build_email(), build_account(), PhishingAssessment(risk="low", score=0))
    assert result.importance_level == "P3"
    assert "广告" in result.category_tags
    assert "黑名单" in result.reason or "关键词" in result.reason


def _build_plain_email(subject: str, body: str) -> EmailMessage:
    return EmailMessage(
        account_name="main",
        account_email="me@example.com",
        uid="10",
        message_id="<plain-10@example.com>",
        thread_key="thread-plain",
        subject=subject,
        normalized_subject=subject,
        sender_name="Sender",
        sender_email="colleague@example.org",
        sender_domain="example.org",
        reply_to="",
        to_addresses=["me@example.com"],
        cc_addresses=[],
        sent_at=datetime.now(timezone.utc),
        received_at=datetime.now(timezone.utc),
        body_text=body,
        body_preview=body,
        body_hash="plain10",
        links=[],
        attachments=[],
    )


def test_mixed_sign_learned_keywords_give_net_negative_in_diminishing_mode(tmp_path: Path) -> None:
    generated = tmp_path / "rules.generated.yaml"
    generated.write_text(
        "global:\n"
        "  keyword_weights:\n"
        "    alpha_pos: 8\n"
        "    beta_neg: -6\n"
        "    gamma_neg: -5\n"
        "account_overrides: {}\n",
        encoding="utf-8",
    )
    engine = RulesEngine(Path(__file__).resolve().parents[1] / "rules.yaml", generated)
    account = AccountConfig(
        name="main",
        email_address="me@example.com",
        username="me@example.com",
        imap_host="imap.example.com",
    )
    message = _build_plain_email("alpha_pos", "beta_neg and gamma_neg")
    result = engine.classify(message, account, PhishingAssessment(risk="low", score=0))

    learned_hits = [hit for hit in result.rule_hits if hit.hit_type == "generated_keyword"]
    assert len(learned_hits) == 2
    net_learned = sum(hit.weight for hit in learned_hits)
    assert net_learned == -1.0
    assert result.score == 49


def test_single_sign_learned_keywords_behave_as_before(tmp_path: Path) -> None:
    generated = tmp_path / "rules.generated.yaml"
    generated.write_text(
        "global:\n"
        "  keyword_weights:\n"
        "    beta_neg: -6\n"
        "    gamma_neg: -5\n"
        "account_overrides: {}\n",
        encoding="utf-8",
    )
    engine = RulesEngine(Path(__file__).resolve().parents[1] / "rules.yaml", generated)
    account = AccountConfig(
        name="main",
        email_address="me@example.com",
        username="me@example.com",
        imap_host="imap.example.com",
    )
    message = _build_plain_email("note", "beta_neg and gamma_neg")
    result = engine.classify(message, account, PhishingAssessment(risk="low", score=0))

    learned_hits = [hit for hit in result.rule_hits if hit.hit_type == "generated_keyword"]
    assert len(learned_hits) == 1
    assert learned_hits[0].hit_value == "beta_neg"
    assert learned_hits[0].weight == -9.0
    assert result.score == 41


