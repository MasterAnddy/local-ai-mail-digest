from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
import requests

from config import AccountConfig, AppConfig, ModelConfig, TelegramConfig
from models import EmailMessage
from storage import Storage
from telegram_notifier import TelegramNotifier


def build_config(tmp_path: Path, bot_token: str = "", chat_id: str = "") -> AppConfig:
    return AppConfig(
        project_dir=tmp_path,
        data_dir=tmp_path / "data",
        export_dir=tmp_path / "exports",
        database_path=tmp_path / "data" / "mail.db",
        rules_path=tmp_path / "rules.yaml",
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
        pause_when_process_running=True,
        pause_process_names=["game.exe", "video_editor.exe"],
        pause_check_interval_seconds=15,
        auto_apply_learned_rules=False,
        web_host="127.0.0.1",
        web_port=8765,
        model=ModelConfig(
            ollama_base_url="http://127.0.0.1:11434",
            primary_model="qwen2.5:7b",
            fallback_model="phi4:latest",
            priority_list=["qwen2.5:7b", "phi4:latest"],
            timeout_seconds=30,
            degrade_latency_seconds=10.0,
            use_strongest_available=True,
            busy_cpu_percent=75.0,
            busy_memory_percent=82.0,
        ),
        telegram=TelegramConfig(
            bot_token=bot_token,
            chat_id=chat_id,
            retry_count=3,
            retry_backoff_seconds=0.0,
        ),
        accounts=[],
    )


def _seed_email(storage: Storage) -> int:
    account = AccountConfig(
        name="gmail_main",
        email_address="me@example.com",
        username="me@example.com",
        imap_host="imap.example.com",
    )
    account_id = storage.upsert_account(account)
    now = datetime(2026, 10, 30, 9, 0, tzinfo=timezone.utc)
    msg = EmailMessage(
        account_name="gmail_main",
        account_email="me@example.com",
        uid="101",
        message_id="<msg-101@example.com>",
        thread_key="thread-1",
        subject="面试邀请",
        normalized_subject="面试邀请",
        sender_name="Recruiter",
        sender_email="hr@target-company.com",
        sender_domain="target-company.com",
        reply_to="",
        to_addresses=["me@example.com"],
        cc_addresses=[],
        sent_at=now,
        received_at=now,
        body_text="面试安排",
        body_preview="面试安排",
        body_hash="hash-101",
    )
    email_id, _ = storage.save_email(account_id, msg)
    return email_id


def _sample_p1_row(email_id: int) -> dict[str, Any]:
    return {
        "email_id": email_id,
        "thread_key": "thread-1",
        "normalized_subject": "面试邀请",
        "importance_level": "P1",
        "score": 92,
        "sender_name": "Recruiter",
        "sender_email": "hr@target-company.com",
        "subject": "面试邀请",
        "received_at": "2026-04-03T09:00:00+09:00",
        "account_name": "gmail_main",
        "phishing_risk": "low",
        "category_tags": ["求职", "VIP"],
        "reason": "发件人命中 VIP，且包含面试邀请",
        "action_suggestion": "立即处理",
    }


class _DummyResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


def test_telegram_digest_format_contains_counts_and_sections(tmp_path: Path) -> None:
    config = build_config(tmp_path)
    storage = Storage(config.database_path)
    storage.init_db()
    notifier = TelegramNotifier(config, storage)
    rows = [
        _sample_p1_row(1),
        {
            "email_id": 2,
            "thread_key": "thread-2",
            "normalized_subject": "物流更新",
            "importance_level": "P2",
            "score": 58,
            "sender_name": "Shop",
            "sender_email": "notice@shop.com",
            "subject": "物流更新",
            "received_at": "2026-04-03T10:00:00+09:00",
            "account_name": "gmail_main",
            "phishing_risk": "medium",
            "category_tags": ["通知"],
            "reason": "普通正式通知",
            "action_suggestion": "今天查看",
        },
    ]
    text = notifier._build_digest_message(rows, "2026-04-03")
    assert "每日邮件摘要" in text
    assert "P1 / P2 / P3：1 / 1 / 0" in text
    assert "面试邀请" in text
    assert "统计信息" in text
    assert "1. <b>" in text
    assert "求职专区" in text
    assert "等级：P1" in text
    assert "⚠️ P1 重要且紧急" not in text


def test_notification_retry_after_skipped_and_failed_then_blocked_after_sent(tmp_path: Path) -> None:
    # 1) Telegram disabled -> records 'skipped' and does not block a later send.
    disabled_config = build_config(tmp_path, bot_token="", chat_id="")
    storage = Storage(disabled_config.database_path)
    storage.init_db()
    email_id = _seed_email(storage)
    row = _sample_p1_row(email_id)
    key = f"p1:{row['thread_key']}"

    disabled_notifier = TelegramNotifier(disabled_config, storage)
    assert disabled_notifier.send_immediate_p1(row) is False
    assert storage.notification_exists(key) is False

    # 2) Telegram enabled, first run fails all retries -> records 'failed' and still does not block retry.
    enabled_config = build_config(tmp_path, bot_token="TOKEN_ABC", chat_id="12345")
    notifier = TelegramNotifier(enabled_config, storage)

    def failing_post(*args: Any, **kwargs: Any) -> Any:
        raise requests.ConnectionError("network down")

    notifier.session.post = failing_post  # type: ignore[method-assign]
    assert notifier.send_immediate_p1(row) is False
    assert storage.notification_exists(key) is False

    # 3) Later retry succeeds -> records 'sent' and blocks further duplicate sends.
    calls: list[dict[str, Any]] = []

    def succeeding_post(url: str, data: dict[str, Any] | None = None, timeout: int = 15) -> _DummyResponse:
        calls.append({"url": url, "data": data, "timeout": timeout})
        return _DummyResponse({"ok": True, "result": {"message_id": 777}})

    notifier.session.post = succeeding_post  # type: ignore[method-assign]
    assert notifier.send_immediate_p1(row) is True
    assert storage.notification_exists(key) is True
    assert len(calls) == 1

    # 4) Once 'sent', subsequent send_immediate_p1 is skipped without calling post again.
    assert notifier.send_immediate_p1(row) is False
    assert len(calls) == 1


def test_token_redacted_from_logs_and_database_on_failure(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    config = build_config(tmp_path, bot_token="SECRET123", chat_id="99999")
    storage = Storage(config.database_path)
    storage.init_db()
    email_id = _seed_email(storage)
    row = _sample_p1_row(email_id)
    notifier = TelegramNotifier(config, storage)

    def raising_post(*args: Any, **kwargs: Any) -> Any:
        raise requests.HTTPError(
            "500 Server Error: Internal Server Error for url: "
            "https://api.telegram.org/botSECRET123/sendMessage"
        )

    notifier.session.post = raising_post  # type: ignore[method-assign]
    with caplog.at_level(logging.WARNING):
        ok = notifier.send_immediate_p1(row)

    assert ok is False
    assert "SECRET123" not in caplog.text
    assert "bot***/sendMessage" in caplog.text

    with storage.connect() as conn:
        notif = conn.execute(
            "SELECT status, error_message, attempts FROM notifications WHERE notification_key = ?",
            (f"p1:{row['thread_key']}",),
        ).fetchone()
    assert notif is not None
    assert notif["status"] == "failed"
    assert notif["attempts"] == 3
    assert "SECRET123" not in (notif["error_message"] or "")
    assert "bot***/sendMessage" in (notif["error_message"] or "")


def test_p1_message_escapes_action_suggestion(tmp_path: Path) -> None:
    config = build_config(tmp_path)
    storage = Storage(config.database_path)
    storage.init_db()
    notifier = TelegramNotifier(config, storage)
    row = _sample_p1_row(1)
    row["action_suggestion"] = "立即处理 <script>&check</script>"
    msg = notifier._build_p1_message(row)
    assert "<script>" not in msg
    assert "&lt;script&gt;&amp;check&lt;/script&gt;" in msg

