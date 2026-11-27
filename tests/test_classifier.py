from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from classifier import EmailClassifier
from config import AccountConfig, ModelConfig
from models import ClassificationResult, EmailMessage
from rules_engine import RulesEngine


class FakeRouter:
    def __init__(self, payload: str | None) -> None:
        self.payload = payload

    def infer(self, messages: list[dict[str, str]]) -> dict[str, str] | None:
        if not self.payload:
            return None
        return {"model": "fake-model", "content": self.payload}


def build_account() -> AccountConfig:
    return AccountConfig(
        name="job_mail",
        email_address="me@example.com",
        username="me@example.com",
        imap_host="imap.example.com",
        password="secret",
    )


def build_email() -> EmailMessage:
    return EmailMessage(
        account_name="job_mail",
        account_email="me@example.com",
        uid="1",
        message_id="<job-1@example.com>",
        thread_key="thread-job",
        subject="Interview schedule confirmation",
        normalized_subject="Interview schedule confirmation",
        sender_name="Recruiter",
        sender_email="recruiter@target-company.com",
        sender_domain="target-company.com",
        reply_to="recruiter@target-company.com",
        to_addresses=["me@example.com"],
        cc_addresses=[],
        sent_at=datetime.now(timezone.utc),
        received_at=datetime.now(timezone.utc),
        body_text="We would like to invite you for an interview. Please confirm your schedule today.",
        body_preview="We would like to invite you for an interview.",
        body_hash="abc123",
        links=["https://target-company.com/interview"],
        attachments=[],
    )


def test_classifier_keeps_job_mail_out_of_p3(tmp_path: Path) -> None:
    rules_path = Path(__file__).resolve().parents[1] / "rules.yaml"
    generated_path = tmp_path / "rules.generated.yaml"
    generated_path.write_text("global:\n  keyword_weights: {}\naccount_overrides: {}\n", encoding="utf-8")
    engine = RulesEngine(rules_path, generated_path)
    router = FakeRouter(
        """
        {
          "importance_level": "P3",
          "score": 20,
          "reason": "内容普通",
          "action_suggestion": "可以忽略",
          "phishing_risk": "low",
          "category_tags": ["求职"]
        }
        """
    )
    classifier = EmailClassifier(engine, router)
    result = classifier.classify(build_email(), build_account())
    assert result.importance_level in {"P1", "P2"}
    assert "求职" in result.category_tags


def test_classify_rules_only_merges_account_rules_once(tmp_path: Path, monkeypatch) -> None:
    rules_path = Path(__file__).resolve().parents[1] / "rules.yaml"
    generated_path = tmp_path / "rules.generated.yaml"
    generated_path.write_text("global:\n  keyword_weights: {}\naccount_overrides: {}\n", encoding="utf-8")
    engine = RulesEngine(rules_path, generated_path)

    calls = 0
    original_merge = engine.merge_for_account

    def counted_merge(account: AccountConfig) -> dict:
        nonlocal calls
        calls += 1
        return original_merge(account)

    monkeypatch.setattr(engine, "merge_for_account", counted_merge)
    classifier = EmailClassifier(engine, FakeRouter(None))

    result = classifier.classify_rules_only(build_email(), build_account())
    assert calls == 1
    assert result.importance_level == "P1"

    classifier.classify(build_email(), build_account())
    assert calls == 2


