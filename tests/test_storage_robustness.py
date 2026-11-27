from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from config import AccountConfig, AppConfig, ModelConfig, TelegramConfig
from main import bootstrap
from models import ClassificationResult, EmailMessage, RuleHit
from storage import Storage


def _make_account(
    name: str = "main",
    email: str = "user@example.com",
    *,
    enabled: bool = True,
    vip_senders: list[str] | None = None,
    vip_domains: list[str] | None = None,
    whitelist_senders: list[str] | None = None,
    blacklist_senders: list[str] | None = None,
) -> AccountConfig:
    return AccountConfig(
        name=name,
        email_address=email,
        username=email,
        imap_host="imap.example.com",
        imap_port=993,
        password="secret",
        enabled=enabled,
        vip_senders=vip_senders or [],
        vip_domains=vip_domains or [],
        whitelist_senders=whitelist_senders or [],
        blacklist_senders=blacklist_senders or [],
    )


def _make_message(
    account: AccountConfig,
    uid: str,
    received_at: datetime,
    subject: str = "测试邮件",
) -> EmailMessage:
    return EmailMessage(
        account_name=account.name,
        account_email=account.email_address,
        uid=uid,
        message_id=f"<{uid}@{account.email_address}>",
        thread_key=f"thread-{uid}",
        subject=subject,
        normalized_subject=subject,
        sender_name="Sender",
        sender_email="sender@company.com",
        sender_domain="company.com",
        reply_to="",
        to_addresses=[account.email_address],
        cc_addresses=[],
        sent_at=received_at,
        received_at=received_at,
        body_text="正文内容",
        body_preview="正文内容",
        body_hash=f"hash-{account.name}-{uid}",
    )


def _make_classification(level: str = "P2", risk: str = "low") -> ClassificationResult:
    return ClassificationResult(
        importance_level=level,
        score=80 if level == "P1" else 60,
        reason="命中测试规则",
        action_suggestion="立即处理" if level == "P1" else "今天查看",
        phishing_risk=risk,
        category_tags=["工作"],
        phishing_reasons=[],
        rule_hits=[RuleHit(hit_type="vip_sender", hit_value="sender@company.com", weight=18.0, reason="VIP")],
        source="rules",
    )


def _seed_full_account_graph(storage: Storage, account: AccountConfig, uid: str) -> tuple[int, int]:
    account_id = storage.upsert_account(account)
    received = datetime.fromisoformat("2026-10-30T10:00:00+09:00")
    email_id, _ = storage.save_email(account_id, _make_message(account, uid, received))
    storage.save_classification(email_id, _make_classification("P2", "low"))
    storage.record_notification(
        "p1_immediate",
        f"p1:{account.email_address}:{uid}",
        "sent",
        email_id=email_id,
        telegram_message_id="100",
        attempts=1,
    )
    storage.apply_manual_correction(email_id, "P1", "medium", "人工上调")
    return account_id, email_id


def test_notification_exists_only_for_sent_status(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "mail.db")
    storage.init_db()

    key_failed = "digest:2026-10-30:1"
    storage.record_notification("digest", key_failed, "failed", attempts=3, error_message="timeout")
    assert storage.notification_exists(key_failed) is False

    key_skipped = "digest:2026-10-30:2"
    storage.record_notification("digest", key_skipped, "skipped", attempts=0)
    assert storage.notification_exists(key_skipped) is False

    # Retrying a previously failed notification and succeeding overwrites the row to 'sent'.
    storage.record_notification("digest", key_failed, "sent", telegram_message_id="42", attempts=1)
    assert storage.notification_exists(key_failed) is True


def test_delete_account_and_delete_accounts_by_email_remove_dependents_and_preserve_others(
    tmp_path: Path,
) -> None:
    storage = Storage(tmp_path / "mail.db")
    storage.init_db()

    acc1 = _make_account("acc1", "first@example.com")
    acc2 = _make_account("acc2", "second@example.com")
    acc3 = _make_account("acc3", "third@example.com")

    acc1_id, email1_id = _seed_full_account_graph(storage, acc1, "1")
    acc2_id, email2_id = _seed_full_account_graph(storage, acc2, "2")
    acc3_id, email3_id = _seed_full_account_graph(storage, acc3, "3")

    # 1) delete_account by id
    storage.delete_account(acc1_id)

    # 2) delete_accounts_by_email (case-insensitive)
    deleted_count = storage.delete_accounts_by_email(["SECOND@example.com"])
    assert deleted_count == 1

    with storage.connect() as conn:
        remaining_accounts = [row["id"] for row in conn.execute("SELECT id FROM accounts").fetchall()]
        remaining_emails = [row["id"] for row in conn.execute("SELECT id FROM emails").fetchall()]
        remaining_classifications = [
            row["email_id"] for row in conn.execute("SELECT DISTINCT email_id FROM classifications").fetchall()
        ]
        remaining_hits = [
            row["email_id"] for row in conn.execute("SELECT DISTINCT email_id FROM rule_hits").fetchall()
        ]
        remaining_notifs = [
            row["email_id"] for row in conn.execute("SELECT DISTINCT email_id FROM notifications").fetchall()
        ]
        remaining_corrections = [
            row["email_id"] for row in conn.execute("SELECT DISTINCT email_id FROM user_corrections").fetchall()
        ]

    assert remaining_accounts == [acc3_id]
    assert remaining_emails == [email3_id]
    assert remaining_classifications == [email3_id]
    assert remaining_hits == [email3_id]
    assert remaining_notifs == [email3_id]
    assert remaining_corrections == [email3_id]
    assert email1_id not in remaining_emails
    assert email2_id not in remaining_emails
    assert acc2_id not in remaining_accounts


def test_insert_account_if_missing_and_bootstrap_preserve_existing_account_edits(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "data" / "mail.db"
    storage = Storage(db_path)
    storage.init_db()

    # Simulate an account edited in the web panel (disabled + custom VIP/white/black lists).
    edited = _make_account(
        name="panel_edited_name",
        email="user@example.com",
        enabled=False,
        vip_senders=["ceo@company.com"],
        vip_domains=["vip.example.com"],
        whitelist_senders=["trusted@example.com"],
        blacklist_senders=["spam@bad.example"],
    )
    original_id = storage.upsert_account(edited)

    # .env has default settings for the same email address.
    env_account = _make_account(
        name="env_default_name",
        email="USER@example.com",
        enabled=True,
        vip_senders=[],
        vip_domains=[],
    )
    returned_id = storage.insert_account_if_missing(env_account)
    assert returned_id == original_id

    rules_path = tmp_path / "rules.yaml"
    rules_path.write_text("global: {}\n", encoding="utf-8")
    config = AppConfig(
        project_dir=tmp_path,
        data_dir=tmp_path / "data",
        export_dir=tmp_path / "exports",
        database_path=db_path,
        rules_path=rules_path,
        generated_rules_path=tmp_path / "rules.generated.yaml",
        env_path=tmp_path / ".env",
        timezone="Asia/Tokyo",
        fetch_unread_only=True,
        scan_since_date=None,
        max_email_body_chars=4000,
        thread_group_window_minutes=180,
        p1_immediate_push=True,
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
        accounts=[env_account],
    )
    services = bootstrap(config)
    assert services.account_ids[env_account.email_address] == original_id

    accounts = storage.list_accounts(include_disabled=True)
    assert len(accounts) == 1
    saved = accounts[0]
    assert saved.name == "panel_edited_name"
    assert saved.enabled is False
    assert saved.vip_senders == ["ceo@company.com"]
    assert saved.vip_domains == ["vip.example.com"]
    assert saved.whitelist_senders == ["trusted@example.com"]
    assert saved.blacklist_senders == ["spam@bad.example"]


def test_list_email_rows_uses_local_timezone_date_window(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "mail.db")
    storage.init_db()

    account = _make_account("tokyo_box", "tokyo@example.com")
    account_id = storage.upsert_account(account)

    # 2026-10-30 01:30 JST is 2026-10-29 16:30 UTC.
    received_jst = datetime.fromisoformat("2026-10-30T01:30:00+09:00")
    email_id, _ = storage.save_email(
        account_id,
        _make_message(account, "jst-early-morning", received_jst, subject="凌晨邮件"),
    )
    storage.save_classification(email_id, _make_classification("P1", "low"))

    rows_oct_30 = storage.list_email_rows(
        from_date="2026-10-30",
        to_date="2026-10-30",
        tz="Asia/Tokyo",
    )
    assert [row["email_id"] for row in rows_oct_30] == [email_id]

    rows_oct_30_tzinfo = storage.list_email_rows(
        from_date="2026-10-30",
        to_date="2026-10-30",
        tz=ZoneInfo("Asia/Tokyo"),
    )
    assert [row["email_id"] for row in rows_oct_30_tzinfo] == [email_id]

    rows_oct_29 = storage.list_email_rows(
        from_date="2026-10-29",
        to_date="2026-10-29",
        tz="Asia/Tokyo",
    )
    assert rows_oct_29 == []


def test_apply_manual_correction_rejects_invalid_values_and_writes_nothing(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "mail.db")
    storage.init_db()

    account = _make_account("main", "user@example.com")
    account_id = storage.upsert_account(account)
    received = datetime.fromisoformat("2026-10-30T12:00:00+09:00")
    email_id, _ = storage.save_email(account_id, _make_message(account, "msg-1", received))
    storage.save_classification(email_id, _make_classification("P2", "low"))

    with pytest.raises(ValueError):
        storage.apply_manual_correction(email_id, "P0", "low", "bad level")

    with pytest.raises(ValueError):
        storage.apply_manual_correction(email_id, "P1", "severe", "bad risk")

    with storage.connect() as conn:
        correction_count = conn.execute("SELECT COUNT(*) AS cnt FROM user_corrections").fetchone()["cnt"]
        classifications = conn.execute(
            "SELECT importance_level, phishing_risk, is_latest, source FROM classifications WHERE email_id = ?",
            (email_id,),
        ).fetchall()

    assert correction_count == 0
    assert len(classifications) == 1
    assert classifications[0]["importance_level"] == "P2"
    assert classifications[0]["phishing_risk"] == "low"
    assert classifications[0]["is_latest"] == 1
    assert classifications[0]["source"] == "rules"


def test_init_db_creates_indexes_and_sets_busy_timeout(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "mail.db")
    storage.init_db()

    with storage.connect() as conn:
        indexes = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()
        }
        busy_timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]

    assert "idx_user_corrections_email_corrected" in indexes
    assert "idx_emails_received_at" in indexes
    assert int(busy_timeout) == 5000
    assert str(journal_mode).lower() == "wal"
