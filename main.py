from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import uvicorn

from classifier import EmailClassifier
from config import AppConfig, AccountConfig, load_config
from email_fetcher import EmailFetcher
from evaluation import Evaluator, format_report_text, report_to_json
from export_utils import export_records
from model_router import ModelRouter
from models import EmailMessage
from rules_engine import RulesEngine
from runtime_guard import wait_for_paused_processes
from storage import Storage
from telegram_notifier import TelegramNotifier
from weekly_learning import WeeklyLearningEngine
from webapp import create_app

LOGGER = logging.getLogger(__name__)
SCHEDULED_DIGEST_SCAN_LIMIT: int | None = None


@dataclass(slots=True)
class Services:
    storage: Storage
    rules_engine: RulesEngine
    classifier: EmailClassifier
    fetcher: EmailFetcher
    notifier: TelegramNotifier
    learner: WeeklyLearningEngine
    account_ids: dict[str, int]


def configure_logging(verbose: bool = False, stream: Any = None) -> None:
    for candidate in (sys.stdout, sys.stderr):
        try:
            candidate.reconfigure(encoding="utf-8", errors="backslashreplace")
        except Exception:  # noqa: BLE001
            pass
    handlers: list[logging.Handler] = [logging.StreamHandler(stream or sys.stdout)]
    log_path = os.getenv("MAIL_DIGEST_LOG_FILE", "").strip()
    if log_path:
        log_file = Path(log_path)
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=handlers,
        force=True,
    )
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def parse_iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError("日期格式必须是 YYYY-MM-DD") from exc


def local_now(config: AppConfig) -> datetime:
    try:
        return datetime.now(ZoneInfo(config.timezone))
    except (ZoneInfoNotFoundError, ValueError):
        LOGGER.warning("无法加载时区 %s，回退到系统本地时区时间", config.timezone)
        return datetime.now().astimezone()


def build_scheduled_digest_plan(kind: str, now_local: datetime) -> tuple[str, str, str]:
    if kind == "morning":
        target_date = now_local.date() - timedelta(days=1)
        return f"晨报 {target_date.isoformat()}", target_date.isoformat(), target_date.isoformat()
    if kind == "evening":
        target_date = now_local.date()
        return f"晚报 {target_date.isoformat()}", target_date.isoformat(), target_date.isoformat()
    raise ValueError(f"未知摘要类型: {kind}")


def bootstrap(config: AppConfig) -> Services:
    storage = Storage(config.database_path)
    storage.init_db()
    # .env accounts only seed the DB; existing rows (enabled flag, VIP / white /
    # black lists edited in the web panel) are left untouched.
    account_ids = {account.email_address: storage.insert_account_if_missing(account) for account in config.accounts}
    rules_engine = RulesEngine(config.rules_path, config.generated_rules_path)
    classifier = EmailClassifier(rules_engine, ModelRouter(config.model))
    fetcher = EmailFetcher(config.max_email_body_chars)
    notifier = TelegramNotifier(config, storage)
    learner = WeeklyLearningEngine(storage, rules_engine)
    return Services(
        storage=storage,
        rules_engine=rules_engine,
        classifier=classifier,
        fetcher=fetcher,
        notifier=notifier,
        learner=learner,
        account_ids=account_ids,
    )


def resolve_accounts(config: AppConfig, services: Services) -> list[AccountConfig]:
    db_accounts = services.storage.list_accounts(include_disabled=False)
    if db_accounts:
        return db_accounts
    return [account for account in config.accounts if account.enabled]


def run_scan(
    config: AppConfig,
    services: Services,
    limit: int | None = None,
    unread_only: bool | None = None,
    send_p1: bool | None = None,
    since_date: date | None = None,
    reclassify: bool = False,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    effective_unread_only = config.fetch_unread_only if unread_only is None else unread_only
    immediate_p1 = config.p1_immediate_push if send_p1 is None else send_p1
    effective_since_date = since_date or config.scan_since_date
    if reclassify and immediate_p1:
        LOGGER.info("重跑分类模式：本次关闭 P1 即时推送，避免历史邮件重复轰炸 Telegram。")
        immediate_p1 = False
    LOGGER.info(
        "开始扫描，参数: unread_only=%s limit=%s since=%s immediate_p1=%s reclassify=%s",
        effective_unread_only,
        limit or "ALL",
        effective_since_date.isoformat() if effective_since_date else "不限",
        immediate_p1,
        reclassify,
    )
    if config.pause_when_process_running:
        wait_for_paused_processes(
            config.pause_process_names,
            config.pause_check_interval_seconds,
            services.classifier.model_router.unload_configured_models,
        )
    services.rules_engine.reload()

    accounts = resolve_accounts(config, services)
    if not accounts:
        LOGGER.warning("当前没有可用邮箱账户，请先在 .env 或 Web 面板中添加账户。")
        return []

    for account in accounts:
        if not account.enabled:
            continue
        LOGGER.info(
            "开始抓取邮箱: %s (%s via %s:%s)",
            account.name,
            account.email_address,
            account.imap_host,
            account.imap_port,
        )
        # One broken mailbox (DNS, socket, login, search failure) must not abort
        # the remaining accounts. `except Exception` does not catch
        # KeyboardInterrupt / SystemExit, so Ctrl+C still stops the scan.
        try:
            _scan_account(
                config,
                services,
                account,
                results,
                unread_only=effective_unread_only,
                limit=limit,
                since_date=effective_since_date,
                immediate_p1=immediate_p1,
                reclassify=reclassify,
            )
        except Exception:  # noqa: BLE001
            LOGGER.exception("邮箱 %s (%s) 扫描失败，已跳过该账户，继续处理下一个邮箱", account.name, account.email_address)
            continue
    LOGGER.info("扫描完成，共处理 %s 条邮件记录", len(results))
    return results


def _scan_account(
    config: AppConfig,
    services: Services,
    account: AccountConfig,
    results: list[dict[str, Any]],
    *,
    unread_only: bool,
    limit: int | None,
    since_date: date | None,
    immediate_p1: bool,
    reclassify: bool,
) -> None:
    # Never overwrite account settings during a scan: the account normally
    # comes from the DB already, so this is just an id lookup.
    account_id = services.storage.insert_account_if_missing(account)
    services.account_ids[account.email_address] = account_id
    skip_message_ids = None if reclassify else services.storage.list_classified_message_ids(account_id)
    messages = services.fetcher.fetch(
        account,
        unread_only=unread_only,
        limit=limit,
        since_date=since_date,
        skip_message_ids=skip_message_ids,
    )
    services.storage.mark_account_seen(account_id)
    LOGGER.info("抓取到 %s 封邮件: %s", len(messages), account.name)
    if not messages:
        LOGGER.info("邮箱 %s 当前没有符合条件的邮件", account.name)
    for index, message in enumerate(messages, start=1):
        if config.pause_when_process_running:
            wait_for_paused_processes(
                config.pause_process_names,
                config.pause_check_interval_seconds,
                services.classifier.model_router.unload_configured_models,
            )
        LOGGER.info(
            "[%s] 处理进度 %s/%s: %s | %s",
            account.name,
            index,
            len(messages),
            message.subject[:80],
            message.sender_email,
        )
        # A failure while classifying or saving one message is logged and
        # skipped; the account's remaining messages are still processed.
        try:
            _process_message(services, account, account_id, message, results, immediate_p1=immediate_p1, reclassify=reclassify)
        except Exception:  # noqa: BLE001
            LOGGER.exception(
                "[%s] 处理邮件失败，已跳过: %s | %s",
                account.name,
                str(getattr(message, "subject", ""))[:80],
                getattr(message, "sender_email", ""),
            )


def _process_message(
    services: Services,
    account: AccountConfig,
    account_id: int,
    message: EmailMessage,
    results: list[dict[str, Any]],
    *,
    immediate_p1: bool,
    reclassify: bool,
) -> None:
    email_id, inserted = services.storage.save_email(account_id, message)
    latest = services.storage.get_latest_classification(email_id)
    if inserted or latest is None or reclassify:
        classification = services.classifier.classify(message, account)
        services.storage.save_classification(email_id, classification)
        row = services.storage.get_email_detail(email_id)
        if row:
            results.append(row)
            LOGGER.info(
                "[%s] 分类完成: %s -> %s (%s, 分数=%s, 来源=%s)",
                account.name,
                message.subject[:60],
                classification.importance_level,
                classification.phishing_risk,
                classification.score,
                classification.source,
            )
            if immediate_p1 and classification.importance_level == "P1":
                LOGGER.info("[%s] 触发 P1 立即推送: %s", account.name, message.subject[:60])
                services.notifier.send_immediate_p1(row)
    else:
        row = services.storage.get_email_detail(email_id)
        if row:
            results.append(row)
            LOGGER.info(
                "[%s] 复用已有分类: %s -> %s (%s)",
                account.name,
                message.subject[:60],
                row["importance_level"],
                row["source"],
            )


def run_digest(
    config: AppConfig,
    services: Services,
    digest_label: str | None = None,
    refresh_before_digest: bool = False,
    from_date: str | None = None,
    to_date: str | None = None,
    unread_only: bool = True,
) -> int:
    if refresh_before_digest:
        run_scan(config, services)
    digest_label = digest_label or local_now(config).strftime("%Y-%m-%d")
    LOGGER.info(
        "准备发送摘要: label=%s from=%s to=%s unread_only=%s",
        digest_label,
        from_date or "不限",
        to_date or "不限",
        unread_only,
    )
    rows = services.storage.list_email_rows(
        unread_only=unread_only,
        from_date=from_date,
        to_date=to_date,
        limit=1000,
        tz=config.timezone,
    )
    if not rows:
        LOGGER.info("当前没有符合条件的邮件，无需发送摘要。")
        return 0
    sent = services.notifier.send_digest(rows, digest_label)
    LOGGER.info("摘要发送完成，共发送 %s 条 Telegram 消息", sent)
    return sent


def run_evaluate(
    services: Services,
    days: int | None = None,
    limit: int | None = None,
    use_model: bool = False,
    include_accepted: bool = True,
    accepted_limit: int = 300,
    accepted_min_age_days: int = 3,
    example_limit: int = 8,
    as_json: bool = False,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Score the current classifier against stored human corrections."""
    services.rules_engine.reload()
    evaluator = Evaluator(services.storage, services.classifier, use_model=use_model)
    report = evaluator.evaluate(
        days=days,
        limit=limit,
        include_accepted=include_accepted,
        accepted_limit=accepted_limit,
        accepted_min_age_days=accepted_min_age_days,
    )
    rendered = (
        json.dumps(report_to_json(report), ensure_ascii=False, indent=2)
        if as_json
        else format_report_text(report, example_limit=example_limit)
    )
    print(rendered)
    if output_path:
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered, encoding="utf-8")
        LOGGER.info("评估报告已写入: %s", target)
    LOGGER.info(
        "评估完成: 强标注样本=%s 修好=%s 仍错=%s 新错=%s",
        report["corrections"]["sample_size"],
        len(report["corrections"]["fixed"]),
        len(report["corrections"]["still_wrong"]),
        len(report["corrections"]["newly_wrong"]),
    )
    return report


def run_learning(services: Services, days: int, apply: bool) -> list[dict[str, Any]]:
    suggestions = services.learner.generate_suggestions(days=days, auto_apply=apply)
    LOGGER.info("学习完成，生成 %s 条建议", len(suggestions))
    return suggestions


def run_scheduled_digest(config: AppConfig, services: Services, kind: str) -> int:
    now_local = local_now(config)
    digest_label, from_date, to_date = build_scheduled_digest_plan(kind, now_local)
    LOGGER.info(
        "执行计划任务摘要: kind=%s now=%s label=%s scan_limit=%s",
        kind,
        now_local.isoformat(),
        digest_label,
        SCHEDULED_DIGEST_SCAN_LIMIT or "ALL",
    )
    run_scan(config, services, limit=SCHEDULED_DIGEST_SCAN_LIMIT)
    return run_digest(
        config,
        services,
        digest_label=digest_label,
        from_date=from_date,
        to_date=to_date,
        unread_only=False,
    )


def run_startup_catchup(config: AppConfig, services: Services) -> int:
    now_local = local_now(config)
    LOGGER.info("执行开机补跑检查: now=%s timezone=%s", now_local.isoformat(), config.timezone)
    run_scan(config, services, limit=SCHEDULED_DIGEST_SCAN_LIMIT)

    sent = 0
    if now_local.hour >= 8:
        digest_label, from_date, to_date = build_scheduled_digest_plan("morning", now_local)
        sent += run_digest(
            config,
            services,
            digest_label=digest_label,
            from_date=from_date,
            to_date=to_date,
            unread_only=False,
        )
    if now_local.hour >= 19:
        digest_label, from_date, to_date = build_scheduled_digest_plan("evening", now_local)
        sent += run_digest(
            config,
            services,
            digest_label=digest_label,
            from_date=from_date,
            to_date=to_date,
            unread_only=False,
        )
    if sent == 0:
        LOGGER.info("当前时间尚未达到晨报或晚报补发时点，本次仅执行开机扫描。")
    return sent


def run_delete_accounts(services: Services, emails: list[str]) -> int:
    deleted = services.storage.delete_accounts_by_email(emails)
    LOGGER.info("已删除 %s 个邮箱账户记录", deleted)
    return deleted


def run_export(config: AppConfig, services: Services, fmt: str, output_path: str | None) -> Path:
    filename = output_path or str(config.export_dir / f"mail_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{fmt}")
    path = export_records(services.storage, Path(filename), fmt)
    LOGGER.info("导出完成: %s", path)
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local AI 邮件分级 + Telegram 推送")
    parser.add_argument("--env-file", default=None, help="自定义 .env 路径")
    parser.add_argument("--verbose", action="store_true", help="输出更详细的终端进度日志")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init-db", help="初始化 sqlite 数据库")

    scan_parser = subparsers.add_parser("scan", help="抓取邮件并分类")
    scan_parser.add_argument("--limit", type=int, default=None, help="每个邮箱最多抓取多少封")
    scan_parser.add_argument("--all", action="store_true", help="抓取所有邮件，而非仅未读")
    scan_parser.add_argument("--no-send-p1", action="store_true", help="扫描时不立即推送 P1")
    scan_parser.add_argument("--since", type=parse_iso_date, default=None, help="只扫描该日期及之后的邮件，格式 YYYY-MM-DD")
    scan_parser.add_argument(
        "--reclassify",
        action="store_true",
        help="对已存在的邮件也重新跑一次分类（改完规则后用；本模式自动关闭 P1 即时推送）",
    )

    digest_parser = subparsers.add_parser("digest", help="发送 Telegram 每日摘要")
    digest_parser.add_argument("--refresh", action="store_true", help="发送前先执行一次扫描")
    digest_parser.add_argument("--label", default=None, help="自定义摘要标签")
    digest_parser.add_argument("--from-date", type=parse_iso_date, default=None, help="摘要起始日期，格式 YYYY-MM-DD")
    digest_parser.add_argument("--to-date", type=parse_iso_date, default=None, help="摘要结束日期，格式 YYYY-MM-DD")
    digest_parser.add_argument("--all-status", action="store_true", help="摘要包含该时间范围内的所有已处理邮件，而非仅未读")

    scheduled_digest_parser = subparsers.add_parser("scheduled-digest", help="按固定规则发送晨报或晚报")
    scheduled_digest_parser.add_argument("--kind", choices=["morning", "evening"], required=True, help="morning=前一天晨报，evening=当天晚报")

    subparsers.add_parser("startup-catchup", help="开机后扫描并补发当天已错过的晨报或晚报")

    daily_parser = subparsers.add_parser("daily-run", help="执行一次完整日报流程")
    daily_parser.add_argument("--limit", type=int, default=None)
    daily_parser.add_argument("--since", type=parse_iso_date, default=None, help="只扫描该日期及之后的邮件，格式 YYYY-MM-DD")

    learn_parser = subparsers.add_parser("learn", help="根据人工修正生成规则建议")
    learn_parser.add_argument("--days", type=int, default=7)
    learn_parser.add_argument("--apply", action="store_true", help="直接写入 rules.generated.yaml")

    evaluate_parser = subparsers.add_parser("evaluate", help="用人工修正记录评估当前分类准确率")
    evaluate_parser.add_argument("--days", type=int, default=None, help="只评估最近 N 天内被修正的邮件")
    evaluate_parser.add_argument("--limit", type=int, default=None, help="最多评估多少条强标注样本")
    evaluate_parser.add_argument("--with-model", action="store_true", help="连同 Ollama 模型一起评估（慢很多，且不可复现）")
    evaluate_parser.add_argument("--no-accepted", action="store_true", help="跳过弱标注回归检查")
    evaluate_parser.add_argument("--accepted-limit", type=int, default=300, help="弱标注回归样本上限")
    evaluate_parser.add_argument("--accepted-min-age-days", type=int, default=3, help="弱标注样本至少已分类多少天")
    evaluate_parser.add_argument("--examples", type=int, default=8, help="每个分类列出多少条样例")
    evaluate_parser.add_argument("--json", action="store_true", help="输出 JSON 而不是文本报告")
    evaluate_parser.add_argument("--output", default=None, help="把报告同时写入指定文件")

    export_parser = subparsers.add_parser("export", help="导出分类结果")
    export_parser.add_argument("--format", choices=["csv", "json"], default="csv")
    export_parser.add_argument("--output", default=None)

    delete_account_parser = subparsers.add_parser("delete-account", help="按邮箱地址直接删除账户记录")
    delete_account_parser.add_argument("--email", action="append", required=True, help="要删除的邮箱地址，可重复传多次")

    web_parser = subparsers.add_parser("web", help="启动本地 Web 面板")
    web_parser.add_argument("--host", default=None)
    web_parser.add_argument("--port", type=int, default=None)

    demo_parser = subparsers.add_parser("demo", help="启动离线演示模式（使用虚拟数据，无需邮箱与模型）")
    demo_parser.add_argument("--reset", action="store_true", help="重置并重新初始化演示数据库")
    demo_parser.add_argument("--no-web", action="store_true", help="仅填充演示数据，不启动 Web 面板")
    demo_parser.add_argument("--host", default="127.0.0.1", help="Web 监听地址（默认: 127.0.0.1）")
    demo_parser.add_argument("--port", type=int, default=8765, help="Web 监听端口（默认: 8765）")
    demo_parser.add_argument("--lang", choices=["zh", "ja"], default="ja", help="Web 面板显示语言（默认: ja）")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    # `evaluate --json` is meant to be piped, so keep stdout pure JSON and push
    # the progress log to stderr.
    machine_readable = args.command == "evaluate" and getattr(args, "json", False)
    configure_logging(verbose=args.verbose, stream=sys.stderr if machine_readable else sys.stdout)
    config = load_config(args.env_file, allow_empty_accounts=args.command in {"init-db", "web", "delete-account", "evaluate", "demo"})

    if args.command == "demo":
        from demo_mode import run_demo

        run_demo(
            config,
            reset=args.reset,
            host=args.host,
            port=args.port,
            open_web=not args.no_web,
            lang=args.lang,
        )
        return 0

    services = bootstrap(config)

    if args.command == "init-db":
        LOGGER.info("数据库初始化完成: %s", config.database_path)
        return 0
    if args.command == "scan":
        run_scan(
            config,
            services,
            limit=args.limit,
            unread_only=not args.all,
            send_p1=not args.no_send_p1,
            since_date=args.since,
            reclassify=args.reclassify,
        )
        return 0
    if args.command == "digest":
        run_digest(
            config,
            services,
            digest_label=args.label,
            refresh_before_digest=args.refresh,
            from_date=args.from_date.isoformat() if args.from_date else None,
            to_date=args.to_date.isoformat() if args.to_date else None,
            unread_only=not args.all_status,
        )
        return 0
    if args.command == "scheduled-digest":
        run_scheduled_digest(config, services, kind=args.kind)
        return 0
    if args.command == "startup-catchup":
        run_startup_catchup(config, services)
        return 0
    if args.command == "daily-run":
        run_scan(config, services, limit=args.limit, since_date=args.since)
        run_digest(config, services)
        return 0
    if args.command == "evaluate":
        run_evaluate(
            services,
            days=args.days,
            limit=args.limit,
            use_model=args.with_model,
            include_accepted=not args.no_accepted,
            accepted_limit=args.accepted_limit,
            accepted_min_age_days=args.accepted_min_age_days,
            example_limit=args.examples,
            as_json=args.json,
            output_path=args.output,
        )
        return 0
    if args.command == "learn":
        run_learning(services, days=args.days, apply=args.apply)
        return 0
    if args.command == "export":
        run_export(config, services, fmt=args.format, output_path=args.output)
        return 0
    if args.command == "delete-account":
        run_delete_accounts(services, emails=args.email)
        return 0
    if args.command == "web":
        host = args.host or config.web_host
        port = args.port or config.web_port
        app = create_app(config)
        uvicorn.run(app, host=host, port=port)
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
