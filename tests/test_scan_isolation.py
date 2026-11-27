from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from config import AccountConfig, AppConfig, ModelConfig, TelegramConfig
from main import Services, run_scan
from models import ClassificationResult, EmailMessage
from rules_engine import RulesEngine
from storage import Storage
from weekly_learning import WeeklyLearningEngine


def _build_config(tmp_path: Path, accounts: list[AccountConfig]) -> AppConfig:
    rules_path = tmp_path / "rules.yaml"
    rules_path.write_text("global: {}\n", encoding="utf-8")
    return AppConfig(
        project_dir=tmp_path,
        data_dir=tmp_path / "data",
        export_dir=tmp_path / "exports",
        database_path=tmp_path / "data" / "mail.db",
        rules_path=rules_path,
        generated_rules_path=tmp_path / "rules.generated.yaml",
        env_path=tmp_path / ".env",
        timezone="Asia/Tokyo",
        fetch_unread_only=True,
        scan_since_date=None,
        max_email_body_chars=4000,
        thread_group_window_minutes=180,
        p1_immediate_push=False,
        daily_digest_hour=20,
        daily_digest_minute=30,
        scan_interval_minutes=60,
        pause_when_process_running=False,
        pause_process_names=[],
        pause_check_interval_seconds=15,
        auto_apply_learned_rules=False,
        web_host="127.0.0.1",
        web_port=8765,
        model=ModelConfig(
            ollama_base_url="http://127.0.0.1:11434",
            primary_model="qwen2.5:7b",
            fallback_model="phi4:latest",
            priority_list=["qwen2.5:7b"],
            timeout_seconds=30,
            degrade_latency_seconds=10.0,
            use_strongest_available=True,
            busy_cpu_percent=75.0,
            busy_memory_percent=82.0,
        ),
        telegram=TelegramConfig(bot_token="", chat_id=""),
        accounts=accounts,
    )


def _make_message(account: AccountConfig, uid: str, subject: str) -> EmailMessage:
    now = datetime(2026, 10, 30, 8, 0, tzinfo=timezone.utc)
    return EmailMessage(
        account_name=account.name,
        account_email=account.email_address,
        uid=uid,
        message_id=f"<{uid}@{account.email_address}>",
        thread_key=f"thread-{uid}",
        subject=subject,
        normalized_subject=subject,
        sender_name="HR",
        sender_email="hr@company.com",
        sender_domain="company.com",
        reply_to="",
        to_addresses=[account.email_address],
        cc_addresses=[],
        sent_at=now,
        received_at=now,
        body_text=subject,
        body_preview=subject,
        body_hash=f"hash-{account.name}-{uid}",
    )


class _StubFetcher:
    def __init__(self, responses: dict[str, list[EmailMessage] | Exception]) -> None:
        self.responses = responses
        self.called_accounts: list[str] = []

    def fetch(
        self,
        account: AccountConfig,
        unread_only: bool = True,
        limit: int | None = None,
        since_date: date | None = None,
        skip_message_ids: set[str] | None = None,
    ) -> list[EmailMessage]:
        self.called_accounts.append(account.name)
        outcome = self.responses[account.name]
        if isinstance(outcome, Exception):
            raise outcome
        return list(outcome)


class _StubClassifier:
    def __init__(self, fail_subjects: set[str] | None = None) -> None:
        self.fail_subjects = fail_subjects or set()

    def classify(self, message: EmailMessage, account: AccountConfig) -> ClassificationResult:
        if message.subject in self.fail_subjects:
            raise RuntimeError(f"classifier failed on {message.subject}")
        return ClassificationResult(
            importance_level="P1",
            score=90,
            reason="测试分类通过",
            action_suggestion="立即处理",
            phishing_risk="low",
            category_tags=["工作"],
            phishing_reasons=[],
            rule_hits=[],
            source="rules",
        )


class _StubNotifier:
    def __init__(self) -> None:
        self.p1_rows: list[dict[str, Any]] = []

    def send_immediate_p1(self, row: dict[str, Any]) -> bool:
        self.p1_rows.append(row)
        return True


def test_run_scan_isolates_broken_account_and_processes_remaining_accounts(tmp_path: Path) -> None:
    acc_broken = AccountConfig(
        name="broken_box",
        email_address="broken@example.com",
        username="broken@example.com",
        imap_host="imap.broken.example",
    )
    acc_healthy = AccountConfig(
        name="healthy_box",
        email_address="healthy@example.com",
        username="healthy@example.com",
        imap_host="imap.healthy.example",
    )
    config = _build_config(tmp_path, [acc_broken, acc_healthy])
    storage = Storage(config.database_path)
    storage.init_db()
    account_ids = {
        acc.email_address: storage.insert_account_if_missing(acc)
        for acc in [acc_broken, acc_healthy]
    }
    rules_engine = RulesEngine(config.rules_path, config.generated_rules_path)
    healthy_msg = _make_message(acc_healthy, "201", "正常邮件")
    fetcher = _StubFetcher(
        {
            "broken_box": ConnectionError("IMAP connect timeout"),
            "healthy_box": [healthy_msg],
        }
    )
    classifier = _StubClassifier()
    notifier = _StubNotifier()
    services = Services(
        storage=storage,
        rules_engine=rules_engine,
        classifier=classifier,  # type: ignore[arg-type]
        fetcher=fetcher,  # type: ignore[arg-type]
        notifier=notifier,  # type: ignore[arg-type]
        learner=WeeklyLearningEngine(storage, rules_engine),
        account_ids=account_ids,
    )

    results = run_scan(config, services, send_p1=True)

    assert fetcher.called_accounts == ["broken_box", "healthy_box"]
    assert len(results) == 1
    assert results[0]["account_name"] == "healthy_box"
    assert results[0]["subject"] == "正常邮件"
    assert results[0]["importance_level"] == "P1"
    assert len(notifier.p1_rows) == 1

    stored_rows = storage.list_email_rows()
    assert len(stored_rows) == 1
    assert stored_rows[0]["subject"] == "正常邮件"


def test_run_scan_isolates_single_message_failure_within_account(tmp_path: Path) -> None:
    acc = AccountConfig(
        name="main_box",
        email_address="main@example.com",
        username="main@example.com",
        imap_host="imap.example.com",
    )
    config = _build_config(tmp_path, [acc])
    storage = Storage(config.database_path)
    storage.init_db()
    account_ids = {acc.email_address: storage.insert_account_if_missing(acc)}
    rules_engine = RulesEngine(config.rules_path, config.generated_rules_path)

    bad_msg = _make_message(acc, "301", "坏邮件触发异常")
    good_msg = _make_message(acc, "302", "后续正常邮件")
    fetcher = _StubFetcher({"main_box": [bad_msg, good_msg]})
    classifier = _StubClassifier(fail_subjects={"坏邮件触发异常"})
    notifier = _StubNotifier()
    services = Services(
        storage=storage,
        rules_engine=rules_engine,
        classifier=classifier,  # type: ignore[arg-type]
        fetcher=fetcher,  # type: ignore[arg-type]
        notifier=notifier,  # type: ignore[arg-type]
        learner=WeeklyLearningEngine(storage, rules_engine),
        account_ids=account_ids,
    )

    results = run_scan(config, services, send_p1=False)

    assert len(results) == 1
    assert results[0]["subject"] == "后续正常邮件"
    stored_rows = storage.list_email_rows()
    assert [row["subject"] for row in stored_rows] == ["后续正常邮件"]
