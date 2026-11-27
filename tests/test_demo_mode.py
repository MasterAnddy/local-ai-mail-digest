"""Tests for offline demo mode (no network access required)."""
from __future__ import annotations

import imaplib
import shutil
import sys
from dataclasses import replace
from pathlib import Path
from email.utils import parseaddr
from urllib.parse import urlsplit

import pytest
import requests
import yaml

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from classifier import EmailClassifier  # noqa: E402
from config import AppConfig, ModelConfig, load_config  # noqa: E402
from demo_mode import DEMO_ACCOUNTS, build_demo_config, run_demo, seed_demo  # noqa: E402
from model_router import ModelRouter  # noqa: E402
from rules_engine import RulesEngine  # noqa: E402
from storage import Storage  # noqa: E402


def _make_dummy_classifier(rules_path: Path, generated_rules_path: Path) -> tuple[RulesEngine, EmailClassifier]:
    rules_engine = RulesEngine(rules_path, generated_rules_path)
    dummy_model_config = ModelConfig(
        ollama_base_url="http://127.0.0.1:11434",
        primary_model="dummy",
        fallback_model="dummy",
        priority_list=["dummy"],
        timeout_seconds=5,
        degrade_latency_seconds=10.0,
        use_strongest_available=False,
        busy_cpu_percent=90.0,
        busy_memory_percent=90.0,
    )
    classifier = EmailClassifier(rules_engine, ModelRouter(dummy_model_config))
    return rules_engine, classifier


def _is_allowed_domain(domain: str) -> bool:
    normalized = domain.lower().strip()
    if not normalized:
        return False
    for base in ("example.com", "example.net", "example.org"):
        if normalized == base or normalized.endswith(f".{base}"):
            return True
    if normalized.endswith(".test") or normalized.endswith(".example"):
        return True
    return False


def test_demo_seeding_creates_expected_data(tmp_path: Path) -> None:
    rules_src = PROJECT_DIR / "rules.yaml"
    rules_dst = tmp_path / "rules.yaml"
    shutil.copy2(rules_src, rules_dst)

    tmp_demo_dir = tmp_path / "demo"
    tmp_demo_dir.mkdir(parents=True, exist_ok=True)
    generated_rules_dst = tmp_demo_dir / "rules.generated.demo.yaml"
    generated_rules_dst.write_text("global: {}\naccount_overrides: {}\n", encoding="utf-8")

    db_path = tmp_demo_dir / "demo_mail_digest.db"
    storage = Storage(db_path)
    storage.init_db()

    rules_engine, classifier = _make_dummy_classifier(rules_dst, generated_rules_dst)
    sample_yaml_path = PROJECT_DIR / "demo" / "sample_emails.yaml"

    count = seed_demo(storage, rules_engine, classifier, sample_path=sample_yaml_path)
    assert count == 18

    with storage.connect() as conn:
        email_count = conn.execute("SELECT count(*) FROM emails").fetchone()[0]
        assert email_count == 18

        latest_classifications = conn.execute(
            "SELECT count(*) FROM classifications WHERE is_latest = 1"
        ).fetchone()[0]
        assert latest_classifications == 18

        # At least one P1
        p1_count = conn.execute(
            "SELECT count(*) FROM classifications WHERE is_latest = 1 AND importance_level = 'P1'"
        ).fetchone()[0]
        assert p1_count >= 1

        # At least one P3
        p3_count = conn.execute(
            "SELECT count(*) FROM classifications WHERE is_latest = 1 AND importance_level = 'P3'"
        ).fetchone()[0]
        assert p3_count >= 1

        # At least one high phishing risk
        high_phish_count = conn.execute(
            "SELECT count(*) FROM classifications WHERE is_latest = 1 AND phishing_risk = 'high'"
        ).fetchone()[0]
        assert high_phish_count >= 1

        # The 2 corrections exist
        correction_count = conn.execute("SELECT count(*) FROM user_corrections").fetchone()[0]
        assert correction_count == 2

    # Check stats page metrics: exactly 1 upward, 1 downward
    stats = storage.weekly_correction_stats(days=7)
    assert stats["total_corrections"] == 2
    assert stats["upward"] == 1
    assert stats["downward"] == 1

    # Verify specific mail outcomes per brief
    with storage.connect() as conn:
        # Scout mail latest level is P1
        scout_row = conn.execute(
            """
            SELECT c.importance_level FROM emails e
            JOIN classifications c ON c.email_id = e.id AND c.is_latest = 1
            WHERE e.subject LIKE '%スカウト%'
            """
        ).fetchone()
        assert scout_row is not None
        assert scout_row["importance_level"] == "P1"

        # CI mail latest level is P3
        ci_row = conn.execute(
            """
            SELECT c.importance_level FROM emails e
            JOIN classifications c ON c.email_id = e.id AND c.is_latest = 1
            WHERE e.subject LIKE '%[CI/CD]%'
            """
        ).fetchone()
        assert ci_row is not None
        assert ci_row["importance_level"] == "P3"

        # Interview mails keep their rule level (no user corrections applied)
        interview_rows = conn.execute(
            """
            SELECT e.id, e.subject, c.importance_level,
                   (SELECT count(*) FROM user_corrections uc WHERE uc.email_id = e.id) AS corr_count
            FROM emails e
            JOIN classifications c ON c.email_id = e.id AND c.is_latest = 1
            WHERE e.subject LIKE '%面接%' OR e.subject LIKE '%面试%' OR e.subject LIKE '%内定%'
            """
        ).fetchall()
        assert len(interview_rows) >= 3
        for r in interview_rows:
            assert r["corr_count"] == 0
            assert r["importance_level"] in ("P1", "P2")


def test_demo_seeding_twice_no_duplicates(tmp_path: Path) -> None:
    rules_src = PROJECT_DIR / "rules.yaml"
    rules_dst = tmp_path / "rules.yaml"
    shutil.copy2(rules_src, rules_dst)

    tmp_demo_dir = tmp_path / "demo"
    tmp_demo_dir.mkdir(parents=True, exist_ok=True)
    generated_rules_dst = tmp_demo_dir / "rules.generated.demo.yaml"
    generated_rules_dst.write_text("global: {}\naccount_overrides: {}\n", encoding="utf-8")

    db_path = tmp_demo_dir / "demo_mail_digest.db"
    storage = Storage(db_path)
    storage.init_db()

    rules_engine, classifier = _make_dummy_classifier(rules_dst, generated_rules_dst)
    sample_yaml_path = PROJECT_DIR / "demo" / "sample_emails.yaml"

    # Seed once
    first_count = seed_demo(storage, rules_engine, classifier, sample_path=sample_yaml_path)
    assert first_count == 18

    # Seed twice without reset
    second_count = seed_demo(storage, rules_engine, classifier, sample_path=sample_yaml_path)
    assert second_count == 18

    with storage.connect() as conn:
        email_count = conn.execute("SELECT count(*) FROM emails").fetchone()[0]
        assert email_count == 18

        latest_classifications = conn.execute(
            "SELECT count(*) FROM classifications WHERE is_latest = 1"
        ).fetchone()[0]
        assert latest_classifications == 18

        correction_count = conn.execute("SELECT count(*) FROM user_corrections").fetchone()[0]
        assert correction_count == 2

        # Scout mail latest level remains P1
        scout_row = conn.execute(
            """
            SELECT c.importance_level FROM emails e
            JOIN classifications c ON c.email_id = e.id AND c.is_latest = 1
            WHERE e.subject LIKE '%スカウト%'
            """
        ).fetchone()
        assert scout_row is not None
        assert scout_row["importance_level"] == "P1"

        # CI mail latest level remains P3
        ci_row = conn.execute(
            """
            SELECT c.importance_level FROM emails e
            JOIN classifications c ON c.email_id = e.id AND c.is_latest = 1
            WHERE e.subject LIKE '%[CI/CD]%'
            """
        ).fetchone()
        assert ci_row is not None
        assert ci_row["importance_level"] == "P3"


def test_demo_seeding_no_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_request(*args, **kwargs):
        raise RuntimeError("网络请求已被严格禁止（演示模式安全测试）")

    def fail_imap(*args, **kwargs):
        raise RuntimeError("IMAP 连接已被严格禁止（演示模式安全测试）")

    monkeypatch.setattr(requests.Session, "request", fail_request)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", fail_imap)
    monkeypatch.setattr(imaplib, "IMAP4", fail_imap)

    rules_src = PROJECT_DIR / "rules.yaml"
    rules_dst = tmp_path / "rules.yaml"
    shutil.copy2(rules_src, rules_dst)

    tmp_demo_dir = tmp_path / "demo"
    tmp_demo_dir.mkdir(parents=True, exist_ok=True)
    generated_rules_dst = tmp_demo_dir / "rules.generated.demo.yaml"
    generated_rules_dst.write_text("global: {}\naccount_overrides: {}\n", encoding="utf-8")

    db_path = tmp_demo_dir / "demo_mail_digest.db"
    storage = Storage(db_path)
    storage.init_db()

    rules_engine, classifier = _make_dummy_classifier(rules_dst, generated_rules_dst)
    sample_yaml_path = PROJECT_DIR / "demo" / "sample_emails.yaml"

    count = seed_demo(storage, rules_engine, classifier, sample_path=sample_yaml_path)
    assert count == 18


def test_run_demo_leaves_real_db_and_generated_rules_untouched(tmp_path: Path) -> None:
    env_file = tmp_path / "test.env"
    env_file.write_text("", encoding="utf-8")

    real_db = tmp_path / "real.db"
    real_rules_gen = tmp_path / "rules.generated.yaml"
    initial_content = "global:\n  blacklist_senders:\n  - spammer@bad.test\naccount_overrides: {}\n"
    real_rules_gen.write_text(initial_content, encoding="utf-8")

    base_config = load_config(env_file=env_file, allow_empty_accounts=True)
    test_config = replace(
        base_config,
        project_dir=tmp_path,
        data_dir=tmp_path / "data",
        export_dir=tmp_path / "exports",
        database_path=real_db,
        rules_path=PROJECT_DIR / "rules.yaml",
        generated_rules_path=real_rules_gen,
    )

    tmp_demo_dir = tmp_path / "demo"
    tmp_demo_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT_DIR / "demo" / "sample_emails.yaml", tmp_demo_dir / "sample_emails.yaml")

    demo_cfg = run_demo(test_config, reset=False, host="127.0.0.1", port=8765, open_web=False)

    # Real DB must NEVER be created
    assert not real_db.exists()

    # Real generated rules must be UNCHANGED
    assert real_rules_gen.read_text(encoding="utf-8") == initial_content

    # Demo config has Telegram disabled
    assert demo_cfg.telegram.enabled is False
    assert demo_cfg.telegram.bot_token == ""

    # Demo DB was created in demo dir, not touching real_db
    assert demo_cfg.database_path.exists()
    assert demo_cfg.database_path != real_db


def test_demo_reset_recreates_database(tmp_path: Path) -> None:
    env_file = tmp_path / "test.env"
    env_file.write_text("", encoding="utf-8")

    base_config = load_config(env_file=env_file, allow_empty_accounts=True)
    tmp_demo_dir = tmp_path / "demo"
    test_config = replace(
        base_config,
        project_dir=tmp_path,
        data_dir=tmp_path / "data",
        export_dir=tmp_path / "exports",
        database_path=tmp_path / "data" / "mail_digest.db",
        rules_path=PROJECT_DIR / "rules.yaml",
    )
    tmp_demo_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT_DIR / "demo" / "sample_emails.yaml", tmp_demo_dir / "sample_emails.yaml")

    cfg1 = run_demo(test_config, reset=False, open_web=False)
    assert cfg1.database_path.exists()

    storage = Storage(cfg1.database_path)
    with storage.connect() as conn:
        conn.execute("CREATE TABLE reset_marker (val TEXT)")
        conn.execute("INSERT INTO reset_marker VALUES ('marker')")

    cfg2 = run_demo(test_config, reset=True, open_web=False)
    assert cfg2.database_path.exists()

    with Storage(cfg2.database_path).connect() as conn:
        tables = [r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        assert "reset_marker" not in tables
        count = conn.execute("SELECT count(*) FROM emails").fetchone()[0]
        assert count == 18


def test_sample_emails_use_only_allowed_domains() -> None:
    sample_path = PROJECT_DIR / "demo" / "sample_emails.yaml"
    payload = yaml.safe_load(sample_path.read_text(encoding="utf-8"))
    entries = payload["emails"]

    for idx, entry in enumerate(entries, start=1):
        sender = entry.get("sender", "")
        _, sender_addr = parseaddr(sender)
        sender_addr = sender_addr or sender
        assert "@" in sender_addr, f"邮件 #{idx} 发件人缺少 '@': {sender}"
        sender_domain = sender_addr.split("@")[-1]
        assert _is_allowed_domain(sender_domain), (
            f"邮件 #{idx} 发件人域名 '{sender_domain}' 不在允许白名单中"
        )

        reply_to = entry.get("reply_to")
        if reply_to:
            _, reply_addr = parseaddr(reply_to)
            reply_addr = reply_addr or reply_to
            assert "@" in reply_addr, f"邮件 #{idx} Reply-To 缺少 '@': {reply_to}"
            reply_domain = reply_addr.split("@")[-1]
            assert _is_allowed_domain(reply_domain), (
                f"邮件 #{idx} Reply-To 域名 '{reply_domain}' 不在允许白名单中"
            )

        for link in entry.get("links") or []:
            parsed = urlsplit(link)
            host = parsed.hostname
            assert host, f"邮件 #{idx} 链接缺少 Host: {link}"
            assert _is_allowed_domain(host), (
                f"邮件 #{idx} 链接域名 '{host}' 不在允许白名单中: {link}"
            )


def test_demo_reset_permission_error_stops_without_reseed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    env_file = tmp_path / "test.env"
    env_file.write_text("", encoding="utf-8")

    base_config = load_config(env_file=env_file, allow_empty_accounts=True)
    tmp_demo_dir = tmp_path / "demo"
    test_config = replace(
        base_config,
        project_dir=tmp_path,
        data_dir=tmp_path / "data",
        export_dir=tmp_path / "exports",
        database_path=tmp_path / "data" / "mail_digest.db",
        rules_path=PROJECT_DIR / "rules.yaml",
    )
    tmp_demo_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT_DIR / "demo" / "sample_emails.yaml", tmp_demo_dir / "sample_emails.yaml")

    cfg1 = run_demo(test_config, reset=False, open_web=False)
    assert cfg1.database_path.exists()

    def fail_unlink(self: Path) -> None:
        raise PermissionError("The process cannot access the file because it is being used by another process.")

    monkeypatch.setattr(Path, "unlink", fail_unlink)

    with pytest.raises(SystemExit) as exc_info:
        run_demo(test_config, reset=True, open_web=False)
    assert exc_info.value.code == 1

    captured = capsys.readouterr()
    assert "无法重置" in captured.err or "无法重置" in captured.out
    assert "リセットできません" in captured.err or "リセットできません" in captured.out


def test_run_demo_prints_only_matching_banner(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    env_file = tmp_path / "test.env"
    env_file.write_text("", encoding="utf-8")

    base_config = load_config(env_file=env_file, allow_empty_accounts=True)
    tmp_demo_dir = tmp_path / "demo"
    test_config = replace(
        base_config,
        project_dir=tmp_path,
        data_dir=tmp_path / "data",
        export_dir=tmp_path / "exports",
        database_path=tmp_path / "data" / "mail_digest.db",
        rules_path=PROJECT_DIR / "rules.yaml",
    )
    tmp_demo_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT_DIR / "demo" / "sample_emails.yaml", tmp_demo_dir / "sample_emails.yaml")

    # ja (default)
    run_demo(test_config, reset=False, open_web=False, lang="ja")
    captured_ja = capsys.readouterr().out
    assert "【オフラインデモモードの準備が完了しました】" in captured_ja
    assert "【离线演示模式已就绪】" not in captured_ja

    # zh
    run_demo(test_config, reset=False, open_web=False, lang="zh")
    captured_zh = capsys.readouterr().out
    assert "【离线演示模式已就绪】" in captured_zh
    assert "【オフラインデモモードの準備が完了しました】" not in captured_zh
