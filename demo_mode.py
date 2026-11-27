"""Offline demo mode for local AI mail digest evaluation.

This module provides a self-contained, offline demonstration environment that can
be run with zero external dependencies (no IMAP mail accounts, no Telegram bot,
and no local or remote Ollama LLM instance).

Safety guarantees:
1. Production database isolation: The demo operates exclusively on an isolated
   SQLite database (`<project>/demo/demo_mail_digest.db`). The production
   database (`config.database_path`) is never created, opened, or altered.
2. Rule configuration isolation: The base `rules.yaml` is treated strictly as
   read-only. User-facing web panel rule edits and automated learning writes
   target `demo/rules.generated.demo.yaml`, leaving `rules.generated.yaml` untouched.
3. Network and notification safety: Telegram notifications are disabled by clearing
   the bot token and chat ID. IMAP fetchers and the model router are never contacted;
   all email classification runs deterministically via `EmailClassifier.classify_rules_only`.
4. Domain compliance: All demo email data strictly uses reserved example domains
   (.example.com, .example.net, .example.org, and .test/.example TLDs) with
   fictional entities, preventing any exposure of real personal data.
"""
from __future__ import annotations

import hashlib
import logging
import re
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path
from typing import Any

import uvicorn
import yaml

from classifier import EmailClassifier
from config import AccountConfig, AppConfig
from email_fetcher import normalize_subject
from model_router import ModelRouter
from models import AttachmentInfo, ClassificationResult, EmailMessage
from rules_engine import RulesEngine
from storage import Storage
from webapp import create_app

LOGGER = logging.getLogger(__name__)

DEMO_ACCOUNTS: list[AccountConfig] = [
    AccountConfig(
        name="demo_work",
        email_address="work@example.com",
        username="work@example.com",
        imap_host="imap.example.com",
        imap_port=993,
        login_mode="password",
        enabled=True,
    ),
    AccountConfig(
        name="demo_private",
        email_address="me@example.net",
        username="me@example.net",
        imap_host="imap.example.net",
        imap_port=993,
        login_mode="password",
        enabled=True,
    ),
]


def build_demo_config(
    config: AppConfig,
    host: str | None = None,
    port: int | None = None,
    demo_dir: Path | None = None,
    ui_lang: str = "ja",
) -> AppConfig:
    """Derive an AppConfig configured strictly for the offline demo environment."""
    resolved_demo_dir = Path(demo_dir) if demo_dir is not None else (config.project_dir / "demo")
    resolved_demo_dir.mkdir(parents=True, exist_ok=True)
    export_dir = resolved_demo_dir / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    database_path = resolved_demo_dir / "demo_mail_digest.db"
    generated_rules_path = resolved_demo_dir / "rules.generated.demo.yaml"

    if not generated_rules_path.exists():
        generated_rules_path.write_text("global: {}\naccount_overrides: {}\n", encoding="utf-8")

    web_host = host if host is not None else config.web_host
    web_port = port if port is not None else config.web_port

    effective_ui_lang = (ui_lang or "ja").lower()
    if effective_ui_lang not in {"zh", "ja"}:
        effective_ui_lang = "ja"

    return replace(
        config,
        data_dir=resolved_demo_dir,
        export_dir=export_dir,
        database_path=database_path,
        generated_rules_path=generated_rules_path,
        telegram=replace(config.telegram, bot_token="", chat_id=""),
        accounts=list(DEMO_ACCOUNTS),
        web_host=web_host,
        web_port=web_port,
        ui_lang=effective_ui_lang,
    )


def seed_demo(
    storage: Storage,
    rules_engine: RulesEngine,
    classifier: EmailClassifier,
    sample_path: Path | str | None = None,
    now: datetime | None = None,
) -> int:
    """Load sample emails from YAML, store and classify them, and apply sample corrections.

    Returns the total number of seeded email records.
    """
    if sample_path is None:
        candidate = storage.database_path.parent / "sample_emails.yaml"
        if candidate.exists():
            sample_path = candidate
        else:
            sample_path = Path(__file__).resolve().parent / "demo" / "sample_emails.yaml"
    else:
        sample_path = Path(sample_path)

    reference_time = now if now is not None else datetime.now(timezone.utc)

    # Upsert the two fictional demo accounts into storage
    account_id_map: dict[str, int] = {}
    account_config_map: dict[str, AccountConfig] = {}
    for acc in DEMO_ACCOUNTS:
        acc_id = storage.upsert_account(acc)
        account_id_map[acc.name] = acc_id
        account_id_map[acc.email_address.lower()] = acc_id
        account_config_map[acc.name] = acc
        account_config_map[acc.email_address.lower()] = acc

    payload = yaml.safe_load(sample_path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and "emails" in payload:
        entries = payload["emails"]
    elif isinstance(payload, list):
        entries = payload
    else:
        raise ValueError(f"样本数据格式错误，期望字典包含 'emails' 键或列表: {sample_path}")

    saved_records: list[int] = []
    declared_corrections: list[tuple[int, dict[str, Any]]] = []
    for idx, item in enumerate(entries, start=1):
        account_key = str(item.get("account", "demo_work")).strip()
        account_config = (
            account_config_map.get(account_key)
            or account_config_map.get(account_key.lower())
            or DEMO_ACCOUNTS[0]
        )
        account_id = (
            account_id_map.get(account_key)
            or account_id_map.get(account_key.lower())
            or account_id_map[DEMO_ACCOUNTS[0].name]
        )

        subject = str(item.get("subject") or "(无主题)")
        norm_subject = normalize_subject(subject)
        sender_raw = str(item.get("sender") or "").strip()
        sender_name, sender_email = parseaddr(sender_raw)
        if not sender_email:
            sender_email = sender_raw.lower()
        else:
            sender_email = sender_email.lower()
        explicit_name = str(item.get("sender_name") or "").strip()
        if explicit_name:
            sender_name = explicit_name
        elif not sender_name:
            sender_name = sender_email

        sender_domain = sender_email.split("@")[-1] if "@" in sender_email else ""
        reply_to_raw = str(item.get("reply_to") or "").strip()
        reply_to = parseaddr(reply_to_raw)[1].lower() if reply_to_raw else ""

        hours_ago = float(item.get("hours_ago", 0))
        received_at = reference_time - timedelta(hours=hours_ago)
        sent_at = received_at

        body_text = str(item.get("body") or "").strip()
        body_preview = re.sub(r"\s+", " ", body_text).strip()[:280]

        message_id = str(
            item.get("message_id")
            or f"<demo-{idx}@{account_config.email_address.split('@')[-1]}>"
        ).strip()
        references = [str(ref).strip() for ref in (item.get("references") or []) if str(ref).strip()]
        in_reply_to = str(item.get("in_reply_to") or "").strip()
        thread_key = str(
            item.get("thread_key")
            or (
                references[-1]
                if references
                else in_reply_to or f"{norm_subject.lower()}::{sender_domain or account_config.name.lower()}"
            )
        )

        body_hash = hashlib.sha256(
            "\n".join(
                [
                    message_id,
                    norm_subject,
                    sender_email,
                    sent_at.isoformat() if sent_at else "",
                    body_preview,
                ]
            ).encode("utf-8", errors="ignore")
        ).hexdigest()

        links = [str(link).strip() for link in (item.get("links") or []) if str(link).strip()]
        attachments = [
            AttachmentInfo(
                filename=str(att).strip(),
                content_type="application/octet-stream",
                size=1024,
            )
            for att in (item.get("attachments") or [])
            if str(att).strip()
        ]

        raw_headers = {
            "From": f"{sender_name} <{sender_email}>" if sender_name != sender_email else sender_email,
            "To": account_config.email_address,
            "Subject": subject,
            "Date": sent_at.isoformat(),
            "Message-ID": message_id,
        }
        if reply_to:
            raw_headers["Reply-To"] = reply_to

        email_msg = EmailMessage(
            account_name=account_config.name,
            account_email=account_config.email_address,
            uid=str(item.get("uid") or f"demo-{idx}"),
            message_id=message_id,
            thread_key=thread_key,
            subject=subject,
            normalized_subject=norm_subject,
            sender_name=sender_name,
            sender_email=sender_email,
            sender_domain=sender_domain,
            reply_to=reply_to,
            to_addresses=[account_config.email_address],
            cc_addresses=[],
            sent_at=sent_at,
            received_at=received_at,
            body_text=body_text,
            body_preview=body_preview,
            body_hash=body_hash,
            has_html=bool(links),
            links=links,
            attachments=attachments,
            references=references,
            in_reply_to=in_reply_to,
            unread=True,
            raw_headers=raw_headers,
        )

        email_id, inserted = storage.save_email(account_id, email_msg)
        if inserted or storage.get_latest_classification(email_id) is None:
            classification = classifier.classify_rules_only(email_msg, account_config)
            storage.save_classification(email_id, classification)
        saved_records.append(email_id)
        demo_corr = item.get("demo_correction")
        if demo_corr and isinstance(demo_corr, dict):
            declared_corrections.append((email_id, demo_corr))

    # Apply manual corrections declared in sample data (only once per mail — no duplicates on re-run)
    for email_id, corr in declared_corrections:
        with storage.connect() as conn:
            has_correction = (
                conn.execute(
                    "SELECT 1 FROM user_corrections WHERE email_id = ? LIMIT 1",
                    (email_id,),
                ).fetchone()
                is not None
            )
        if not has_correction:
            storage.apply_manual_correction(
                email_id=email_id,
                corrected_importance_level=str(corr["level"]),
                corrected_phishing_risk=str(corr.get("risk", "low")),
                note=str(corr.get("note", "")),
            )

    LOGGER.info("演示数据填充完成，共处理 %d 封邮件", len(saved_records))
    return len(saved_records)


def run_demo(
    config: AppConfig,
    reset: bool = False,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_web: bool = True,
    demo_dir: Path | None = None,
    lang: str = "ja",
) -> AppConfig:
    """Configure, seed, and optionally launch the web interface for offline demo mode."""
    demo_config = build_demo_config(config, host=host, port=port, demo_dir=demo_dir, ui_lang=lang)

    if reset:
        LOGGER.info("正在重置演示数据库: %s", demo_config.database_path)
        for ext in ("", "-wal", "-shm"):
            p = demo_config.database_path.with_name(f"{demo_config.database_path.name}{ext}")
            if p.exists():
                try:
                    p.unlink()
                except OSError as err:
                    msg_zh = f"演示数据库正被占用，无法重置（{p}）。请停止正在运行的演示 Web 服务后再试。"
                    msg_ja = f"デモ用データベースが使用中のためリセットできません（{p}）。実行中のデモWebサーバーを停止してから再試行してください。"
                    LOGGER.error("%s\n%s", msg_zh, msg_ja)
                    print(f"[ERROR] {msg_zh}\n[ERROR] {msg_ja}", file=sys.stderr)
                    raise SystemExit(1) from err

    storage = Storage(demo_config.database_path)
    storage.init_db()

    with storage.connect() as conn:
        existing_count = conn.execute("SELECT count(*) FROM emails").fetchone()[0]

    sample_path = demo_config.data_dir / "sample_emails.yaml"
    if not sample_path.exists():
        sample_path = Path(__file__).resolve().parent / "demo" / "sample_emails.yaml"

    if reset or existing_count == 0:
        rules_engine = RulesEngine(demo_config.rules_path, demo_config.generated_rules_path)
        classifier = EmailClassifier(rules_engine, ModelRouter(demo_config.model))
        seed_demo(storage, rules_engine, classifier, sample_path=sample_path)
    else:
        LOGGER.info("复用已存在的演示数据库 (%d 封邮件)，跳过重复播种", existing_count)

    with storage.connect() as conn:
        total = conn.execute("SELECT count(*) FROM emails").fetchone()[0]
        p1 = conn.execute(
            "SELECT count(*) FROM classifications WHERE is_latest = 1 AND importance_level = 'P1'"
        ).fetchone()[0]
        p2 = conn.execute(
            "SELECT count(*) FROM classifications WHERE is_latest = 1 AND importance_level = 'P2'"
        ).fetchone()[0]
        p3 = conn.execute(
            "SELECT count(*) FROM classifications WHERE is_latest = 1 AND importance_level = 'P3'"
        ).fetchone()[0]
        high_phish = conn.execute(
            "SELECT count(*) FROM classifications WHERE is_latest = 1 AND phishing_risk = 'high'"
        ).fetchone()[0]

    url = f"http://{host}:{port}"
    zh_banner = (
        f"\n============================================================\n"
        f"【离线演示模式已就绪】\n"
        f"邮件总数: {total} 封 (P1: {p1}, P2: {p2}, P3: {p3}, 高危钓鱼: {high_phish})\n"
        f"演示数据库: {demo_config.database_path}\n"
        f"Web 控制台: {url}\n"
        f"安全保证: 未连接真实邮箱、未调用大模型、未连接 Telegram\n"
        f"============================================================"
    )
    ja_banner = (
        f"\n============================================================\n"
        f"【オフラインデモモードの準備が完了しました】\n"
        f"メール総数: 全 {total} 件 (P1: {p1}件, P2: {p2}件, P3: {p3}件, 高リスクフィッシング: {high_phish}件)\n"
        f"デモ用DB: {demo_config.database_path}\n"
        f"Web パネル: {url}\n"
        f"安全保証: 実メール口座・AIモデル・Telegram への接続は一切行いません\n"
        f"============================================================\n"
    )
    if demo_config.ui_lang == "zh":
        print(zh_banner)
    else:
        print(ja_banner)

    if open_web:
        app = create_app(demo_config)
        uvicorn.run(app, host=host, port=port)

    return demo_config
