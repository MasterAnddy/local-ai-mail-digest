from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, Request

from config import AccountConfig, AppConfig, ModelConfig, TelegramConfig
from models import ClassificationResult, EmailMessage, RuleHit
from rules_engine import RulesEngine, read_yaml
from webapp import create_app, is_same_origin_request

PROJECT_DIR = Path(__file__).resolve().parents[1]


def _build_config(tmp_path: Path) -> AppConfig:
    rules_path = tmp_path / "rules.yaml"
    rules_path.write_text("global:\n  vip_senders: []\n", encoding="utf-8")
    templates_dir = tmp_path / "templates"
    if (PROJECT_DIR / "templates").exists():
        shutil.copytree(PROJECT_DIR / "templates", templates_dir, dirs_exist_ok=True)
    else:
        templates_dir.mkdir(parents=True, exist_ok=True)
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
        accounts=[],
    )


def _get_endpoint(app: FastAPI, path: str) -> Any:
    for route in app.routes:
        if getattr(route, "path", None) == path:
            return route.endpoint
    raise KeyError(f"Route not found: {path}")


def test_append_list_rule_validates_inputs_on_tmp_rules(tmp_path: Path) -> None:
    rules_path = tmp_path / "rules.yaml"
    generated_path = tmp_path / "rules.generated.yaml"
    rules_path.write_text("global:\n  vip_senders: []\n", encoding="utf-8")

    engine = RulesEngine(rules_path, generated_path)

    # 1) Unknown list_name rejected
    with pytest.raises(ValueError):
        engine.append_list_rule("not_a_real_list", "boss@example.com")

    # 2) Empty / whitespace value rejected
    with pytest.raises(ValueError):
        engine.append_list_rule("vip_senders", "")
    with pytest.raises(ValueError):
        engine.append_list_rule("vip_senders", "   ")

    # 3) Account scope without account_name rejected
    with pytest.raises(ValueError):
        engine.append_list_rule("vip_senders", "boss@example.com", scope="account", account_name=None)
    with pytest.raises(ValueError):
        engine.append_list_rule("vip_senders", "boss@example.com", scope="account", account_name="   ")

    # Invalid calls must not have created or written generated_rules_path
    assert not generated_path.exists()

    # Valid global and account rules succeed
    engine.append_list_rule("vip_senders", "boss@example.com", scope="global")
    engine.append_list_rule("blacklist_domains", "spam.example", scope="account", account_name="work_mail")

    generated = read_yaml(generated_path)
    assert generated["global"]["vip_senders"] == ["boss@example.com"]
    assert generated["account_overrides"]["work_mail"]["blacklist_domains"] == ["spam.example"]


def test_is_same_origin_request_checks_origin_and_referer() -> None:
    host_headers = {"Host": "127.0.0.1:8765"}

    # Same origin via Origin header -> allowed
    assert is_same_origin_request(
        "POST",
        {"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765"},
        "http",
    ) is True

    # Same origin via Referer when Origin absent -> allowed
    assert is_same_origin_request(
        "POST",
        {"Host": "127.0.0.1:8765", "Referer": "http://127.0.0.1:8765/accounts?tab=1"},
        "http",
    ) is True

    # Foreign Origin -> rejected (even if Referer looks local)
    assert is_same_origin_request(
        "POST",
        {
            "Host": "127.0.0.1:8765",
            "Origin": "https://evil.example",
            "Referer": "http://127.0.0.1:8765/accounts",
        },
        "http",
    ) is False

    # Wrong port or null Origin -> rejected
    assert is_same_origin_request(
        "POST",
        {"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:9999"},
        "http",
    ) is False
    assert is_same_origin_request(
        "POST",
        {"Host": "127.0.0.1:8765", "Origin": "null"},
        "http",
    ) is False

    # Foreign Referer when Origin absent -> rejected
    assert is_same_origin_request(
        "POST",
        {"Host": "127.0.0.1:8765", "Referer": "http://attacker.example/csrf.html"},
        "http",
    ) is False

    # No Origin and no Referer headers -> allowed (non-browser clients)
    assert is_same_origin_request("POST", {}, "http") is True
    assert is_same_origin_request("POST", host_headers, "http") is True

    # GET is always allowed regardless of Origin or Referer
    assert is_same_origin_request(
        "GET",
        {"Host": "127.0.0.1:8765", "Origin": "https://evil.example", "Referer": "https://evil.example/page"},
        "http",
    ) is True


def test_webapp_routes_return_400_on_validation_errors_and_delete_account_with_dependents(
    tmp_path: Path,
) -> None:
    config = _build_config(tmp_path)
    app = create_app(config)
    storage = app.state.storage

    account = AccountConfig(
        name="work",
        email_address="work@example.com",
        username="work@example.com",
        imap_host="imap.example.com",
    )
    account_id = storage.upsert_account(account)
    received = datetime.fromisoformat("2026-10-30T10:00:00+09:00")
    email_id, _ = storage.save_email(
        account_id,
        EmailMessage(
            account_name="work",
            account_email="work@example.com",
            uid="1",
            message_id="<1@work.example.com>",
            thread_key="t-1",
            subject="测试主题",
            normalized_subject="测试主题",
            sender_name="Alice",
            sender_email="alice@example.com",
            sender_domain="example.com",
            reply_to="",
            to_addresses=["work@example.com"],
            cc_addresses=[],
            sent_at=received,
            received_at=received,
            body_text="正文",
            body_preview="正文",
            body_hash="hash-1",
        ),
    )
    storage.save_classification(
        email_id,
        ClassificationResult(
            importance_level="P2",
            score=55,
            reason="规则命中",
            action_suggestion="今天查看",
            phishing_risk="low",
            category_tags=["工作"],
            phishing_reasons=[],
            rule_hits=[RuleHit(hit_type="vip_sender", hit_value="alice@example.com", weight=18.0, reason="VIP")],
            source="rules",
        ),
    )

    update_email = _get_endpoint(app, "/email/{email_id}/update")
    bad_level_resp = update_email(email_id=email_id, importance_level="P9", phishing_risk="low", note="")
    assert bad_level_resp.status_code == 400

    bad_risk_resp = update_email(email_id=email_id, importance_level="P1", phishing_risk="extreme", note="")
    assert bad_risk_resp.status_code == 400

    ok_update_resp = update_email(email_id=email_id, importance_level="P1", phishing_risk="high", note="确认紧急")
    assert ok_update_resp.status_code == 303

    add_rule = _get_endpoint(app, "/rules/add")
    assert add_rule(list_name="invalid_list", value="a@b.com", scope="global", account_name="").status_code == 400
    assert add_rule(list_name="vip_senders", value="   ", scope="global", account_name="").status_code == 400
    assert add_rule(list_name="vip_senders", value="a@b.com", scope="account", account_name="").status_code == 400
    assert add_rule(list_name="vip_senders", value="a@b.com", scope="global", account_name="").status_code == 303

    delete_account = _get_endpoint(app, "/accounts/{account_email}/delete")
    del_resp = delete_account(account_email="WORK@example.com")
    assert del_resp.status_code == 303
    assert storage.list_accounts(include_disabled=True) == []
    assert storage.get_email_detail(email_id) is None


def test_webapp_index_filter_respects_configured_timezone(tmp_path: Path) -> None:
    config = _build_config(tmp_path)
    assert config.timezone == "Asia/Tokyo"
    app = create_app(config)
    storage = app.state.storage

    account = AccountConfig(
        name="work",
        email_address="work@example.com",
        username="work@example.com",
        imap_host="imap.example.com",
    )
    account_id = storage.upsert_account(account)

    # Received at 2026-10-30T01:30:00+09:00 (which is 2026-10-29T16:30:00Z UTC)
    received = datetime.fromisoformat("2026-10-30T01:30:00+09:00")
    email_id, _ = storage.save_email(
        account_id,
        EmailMessage(
            account_name="work",
            account_email="work@example.com",
            uid="early-1",
            message_id="<early-1@work.example.com>",
            thread_key="t-early-1",
            subject="早朝の定例連絡",
            normalized_subject="早朝の定例連絡",
            sender_name="Leader",
            sender_email="leader@example.com",
            sender_domain="example.com",
            reply_to="",
            to_addresses=["work@example.com"],
            cc_addresses=[],
            sent_at=received,
            received_at=received,
            body_text="早朝業務の連絡です。",
            body_preview="早朝業務の連絡です。",
            body_hash="early-hash-1",
        ),
    )
    storage.save_classification(
        email_id,
        ClassificationResult(
            importance_level="P2",
            score=50,
            reason="通常業務連絡",
            action_suggestion="今日中に確認",
            phishing_risk="low",
            category_tags=["仕事"],
            phishing_reasons=[],
            rule_hits=[],
            source="rules",
        ),
    )

    index_endpoint = _get_endpoint(app, "/")
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "query_string": b"",
            "app": app,
        }
    )

    # When filtering 2026-10-30 to 2026-10-30 with Asia/Tokyo timezone, the mail must appear
    resp_match = index_endpoint(
        request=request,
        from_date="2026-10-30",
        to_date="2026-10-30",
    )
    assert resp_match.status_code == 200
    assert "早朝の定例連絡" in resp_match.body.decode("utf-8")

    # When filtering 2026-10-29 to 2026-10-29 (the UTC day), it must NOT appear because local day is 2026-10-30
    resp_no_match = index_endpoint(
        request=request,
        from_date="2026-10-29",
        to_date="2026-10-29",
    )
    assert resp_no_match.status_code == 200
    assert "早朝の定例連絡" not in resp_no_match.body.decode("utf-8")
