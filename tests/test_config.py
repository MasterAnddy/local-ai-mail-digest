from __future__ import annotations

from datetime import date
from pathlib import Path

from config import load_config


def test_multi_account_config_parsing(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "TELEGRAM_BOT_TOKEN=test",
                "TELEGRAM_CHAT_ID=123",
                "OLLAMA_API_KEY=secret-key",
                "SCAN_SINCE_DATE=2026-01-01",
                "PAUSE_PROCESS_NAMES=game.exe,video_editor.exe",
                "MAIL_ACCOUNT_1_NAME=gmail_main",
                "MAIL_ACCOUNT_1_EMAIL=me@gmail.com",
                "MAIL_ACCOUNT_1_USERNAME=me@gmail.com",
                "MAIL_ACCOUNT_1_IMAP_HOST=imap.gmail.com",
                "MAIL_ACCOUNT_1_PASSWORD=secret1",
                "MAIL_ACCOUNT_1_VIP_DOMAINS=company.com,target-company.com",
                "MAIL_ACCOUNT_2_NAME=outlook_work",
                "MAIL_ACCOUNT_2_EMAIL=me@outlook.com",
                "MAIL_ACCOUNT_2_USERNAME=me@outlook.com",
                "MAIL_ACCOUNT_2_IMAP_HOST=outlook.office365.com",
                "MAIL_ACCOUNT_2_PASSWORD=secret2",
                "MAIL_ACCOUNT_2_ENABLED=true",
            ]
        ),
        encoding="utf-8",
    )
    config = load_config(env_file)
    assert len(config.accounts) == 2
    assert config.accounts[0].vip_domains == ["company.com", "target-company.com"]
    assert config.accounts[1].imap_host == "outlook.office365.com"
    assert config.model.api_key == "secret-key"
    assert config.scan_since_date == date(2026, 1, 1)
    assert config.pause_when_process_running is True
    assert config.pause_process_names == ["game.exe", "video_editor.exe"]

def test_default_model_is_qwen38_27b(tmp_path: Path, monkeypatch) -> None:
    for key in ("PRIMARY_MODEL", "FALLBACK_MODEL", "MODEL_PRIORITY_LIST"):
        monkeypatch.delenv(key, raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")

    config = load_config(env_file, allow_empty_accounts=True)

    assert config.model.primary_model == "qwen3.8:27b-q5"
    assert config.model.priority_list == ["qwen3.8:27b-q5", "phi4:latest"]
    assert config.model.timeout_seconds == 120


def test_default_pause_process_names_is_empty(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("PAUSE_PROCESS_NAMES", raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")

    config = load_config(env_file, allow_empty_accounts=True)

    assert config.pause_process_names == []

