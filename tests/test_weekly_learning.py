from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from config import AccountConfig
from models import ClassificationResult, EmailMessage
from rules_engine import RulesEngine
from storage import Storage
from weekly_learning import WeeklyLearningEngine


def test_weekly_learning_generates_and_applies_rules(tmp_path: Path) -> None:
    db_path = tmp_path / "mail.db"
    generated_rules = tmp_path / "rules.generated.yaml"
    generated_rules.write_text("global:\n  keyword_weights: {}\naccount_overrides: {}\n", encoding="utf-8")
    rules_engine = RulesEngine(Path(__file__).resolve().parents[1] / "rules.yaml", generated_rules)
    storage = Storage(db_path)
    storage.init_db()

    account = AccountConfig(
        name="gmail_main",
        email_address="me@example.com",
        username="me@example.com",
        imap_host="imap.example.com",
        password="secret",
    )
    account_id = storage.upsert_account(account)
    email_message = EmailMessage(
        account_name="gmail_main",
        account_email="me@example.com",
        uid="5",
        message_id="<mail-5@example.com>",
        thread_key="thread-5",
        subject="Interview follow-up next step",
        normalized_subject="Interview follow-up next step",
        sender_name="Hiring Team",
        sender_email="jobs@target-company.com",
        sender_domain="target-company.com",
        reply_to="jobs@target-company.com",
        to_addresses=["me@example.com"],
        cc_addresses=[],
        sent_at=datetime.now(timezone.utc),
        received_at=datetime.now(timezone.utc),
        body_text="This is the next step for your interview process.",
        body_preview="Next step for your interview process.",
        body_hash="hash-5",
        attachments=[],
        links=[],
    )
    email_id, _ = storage.save_email(account_id, email_message)
    storage.save_classification(
        email_id,
        ClassificationResult(
            importance_level="P2",
            score=60,
            reason="普通通知",
            action_suggestion="今天查看",
            phishing_risk="low",
            category_tags=["求职"],
            source="rules",
        ),
    )
    storage.apply_manual_correction(email_id, "P1", "low", "这类面试跟进我希望更靠前")

    learner = WeeklyLearningEngine(storage, rules_engine)
    suggestions = learner.generate_suggestions(days=7, auto_apply=True)

    assert suggestions
    content = generated_rules.read_text(encoding="utf-8")
    assert "target-company.com" in content or "interview" in content or "jobs@target-company.com" in content


def test_extract_keywords_is_deterministic_with_known_hits_first(tmp_path: Path) -> None:
    db_path = tmp_path / "mail.db"
    generated_rules = tmp_path / "rules.generated.yaml"
    generated_rules.write_text("global:\n  keyword_weights: {}\naccount_overrides: {}\n", encoding="utf-8")
    rules_engine = RulesEngine(Path(__file__).resolve().parents[1] / "rules.yaml", generated_rules)
    storage = Storage(db_path)
    learner = WeeklyLearningEngine(storage, rules_engine)

    text = (
        "zebra_token yankee_token xray_token whiskey_token victor_token uniform_token "
        "tango_token sierra_token romeo_token quebec_token papa_token oscar_token "
        "november_token mike_token lima_token interview schedule"
    )
    first = learner._extract_keywords(text)
    second = learner._extract_keywords(text)

    assert first == second
    assert len(first) == 12
    assert first[:2] == ["interview", "schedule"]
    assert first[2:] == sorted(first[2:])


def test_generate_suggestions_replaces_earlier_pending_rows_without_duplicating(tmp_path: Path) -> None:
    db_path = tmp_path / "mail.db"
    generated_rules = tmp_path / "rules.generated.yaml"
    generated_rules.write_text("global:\n  keyword_weights: {}\naccount_overrides: {}\n", encoding="utf-8")
    rules_engine = RulesEngine(Path(__file__).resolve().parents[1] / "rules.yaml", generated_rules)
    storage = Storage(db_path)
    storage.init_db()

    account = AccountConfig(
        name="gmail_main",
        email_address="me@example.com",
        username="me@example.com",
        imap_host="imap.example.com",
        password="secret",
    )
    account_id = storage.upsert_account(account)
    email_message = EmailMessage(
        account_name="gmail_main",
        account_email="me@example.com",
        uid="6",
        message_id="<mail-6@example.com>",
        thread_key="thread-6",
        subject="Interview schedule confirmation",
        normalized_subject="Interview schedule confirmation",
        sender_name="Hiring Team",
        sender_email="jobs@target-company.com",
        sender_domain="target-company.com",
        reply_to="jobs@target-company.com",
        to_addresses=["me@example.com"],
        cc_addresses=[],
        sent_at=datetime.now(timezone.utc),
        received_at=datetime.now(timezone.utc),
        body_text="Please confirm your interview schedule.",
        body_preview="Please confirm your interview schedule.",
        body_hash="hash-6",
        attachments=[],
        links=[],
    )
    email_id, _ = storage.save_email(account_id, email_message)
    storage.save_classification(
        email_id,
        ClassificationResult(
            importance_level="P2",
            score=60,
            reason="普通通知",
            action_suggestion="今天查看",
            phishing_risk="low",
            category_tags=["求职"],
            source="rules",
        ),
    )
    storage.apply_manual_correction(email_id, "P1", "low", "上调为 P1")

    learner = WeeklyLearningEngine(storage, rules_engine)
    first_run = learner.generate_suggestions(days=7, auto_apply=False)
    rows_after_first = storage.list_learned_rules(limit=100)
    assert len(rows_after_first) == len(first_run)
    assert all(row["status"] == "pending" for row in rows_after_first)

    second_run = learner.generate_suggestions(days=7, auto_apply=False)
    rows_after_second = storage.list_learned_rules(limit=100)
    assert len(rows_after_second) == len(second_run)
    assert len(rows_after_second) == len(rows_after_first)

