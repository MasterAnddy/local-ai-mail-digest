from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


def _default_env_path(project_dir: Path) -> Path:
    configured = os.getenv("LOCAL_AI_MAIL_DIGEST_ENV", "").strip()
    if configured:
        return Path(configured).expanduser()

    local_app_data = os.getenv("LOCALAPPDATA", "").strip()
    if local_app_data:
        local_env = Path(local_app_data) / "SharedProjects" / "local_ai_mail_digest" / ".env"
        if local_env.exists():
            return local_env

    return project_dir / ".env"


def _parse_bool(value: str | bool | None, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int) -> int:
    if value in (None, ""):
        return default
    return int(value)


def _parse_float(value: str | None, default: float) -> float:
    if value in (None, ""):
        return default
    return float(value)


def _parse_date(value: str | None) -> date | None:
    if value in (None, ""):
        return None
    return date.fromisoformat(value.strip())


def _parse_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _dedupe_keep_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    output: list[str] = []
    for item in items:
        normalized = item.strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        output.append(normalized)
    return output


def _resolve_path(project_dir: Path, value: str | None, default: str) -> Path:
    candidate = Path(value or default)
    if candidate.is_absolute():
        return candidate
    return (project_dir / candidate).resolve()


def _value_to_lower_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return _dedupe_keep_order([str(item).strip().lower() for item in value if str(item).strip()])
    return _dedupe_keep_order([item.lower() for item in _parse_csv(str(value or ""))])


@dataclass(slots=True)
class AccountConfig:
    name: str
    email_address: str
    username: str
    imap_host: str
    imap_port: int = 993
    password: str = ""
    login_mode: str = "password"
    enabled: bool = True
    folder: str = "INBOX"
    use_ssl: bool = True
    vip_senders: list[str] = field(default_factory=list)
    vip_domains: list[str] = field(default_factory=list)
    whitelist_senders: list[str] = field(default_factory=list)
    whitelist_domains: list[str] = field(default_factory=list)
    blacklist_senders: list[str] = field(default_factory=list)
    blacklist_domains: list[str] = field(default_factory=list)

    @property
    def identity_key(self) -> str:
        return self.email_address.lower()

    def to_record(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "email_address": self.email_address,
            "username": self.username,
            "imap_host": self.imap_host,
            "imap_port": self.imap_port,
            "password": self.password,
            "login_mode": self.login_mode,
            "enabled": self.enabled,
            "folder": self.folder,
            "use_ssl": self.use_ssl,
            "vip_senders": list(self.vip_senders),
            "vip_domains": list(self.vip_domains),
            "whitelist_senders": list(self.whitelist_senders),
            "whitelist_domains": list(self.whitelist_domains),
            "blacklist_senders": list(self.blacklist_senders),
            "blacklist_domains": list(self.blacklist_domains),
        }


@dataclass(slots=True)
class ModelConfig:
    ollama_base_url: str
    primary_model: str
    fallback_model: str
    priority_list: list[str]
    timeout_seconds: int
    degrade_latency_seconds: float
    use_strongest_available: bool
    busy_cpu_percent: float
    busy_memory_percent: float
    api_key: str = ""
    api_key_header: str = "Authorization"


@dataclass(slots=True)
class TelegramConfig:
    bot_token: str
    chat_id: str
    parse_mode: str = "HTML"
    retry_count: int = 3
    retry_backoff_seconds: float = 2.0

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.chat_id)


@dataclass(slots=True)
class AppConfig:
    project_dir: Path
    data_dir: Path
    export_dir: Path
    database_path: Path
    rules_path: Path
    generated_rules_path: Path
    env_path: Path
    timezone: str
    fetch_unread_only: bool
    scan_since_date: date | None
    max_email_body_chars: int
    thread_group_window_minutes: int
    p1_immediate_push: bool
    daily_digest_hour: int
    daily_digest_minute: int
    scan_interval_minutes: int
    pause_when_process_running: bool
    pause_process_names: list[str]
    pause_check_interval_seconds: int
    auto_apply_learned_rules: bool
    web_host: str
    web_port: int
    model: ModelConfig
    telegram: TelegramConfig
    accounts: list[AccountConfig]
    ui_lang: str = "zh"


def _scan_account_prefixes(env: dict[str, str]) -> list[dict[str, Any]]:
    pattern = re.compile(r"^MAIL_ACCOUNT_(\d+)_(.+)$")
    grouped: dict[str, dict[str, Any]] = {}
    for key, value in env.items():
        match = pattern.match(key)
        if match:
            index, field_name = match.groups()
            grouped.setdefault(index, {})[field_name] = value

    accounts: list[dict[str, Any]] = []
    for index in sorted(grouped, key=lambda item: int(item)):
        raw = grouped[index]
        if not raw.get("EMAIL"):
            continue
        accounts.append(
            {
                "name": raw.get("NAME") or f"account_{index}",
                "email_address": raw.get("EMAIL", "").strip(),
                "username": (raw.get("USERNAME") or raw.get("EMAIL") or "").strip(),
                "imap_host": raw.get("IMAP_HOST", "").strip(),
                "imap_port": _parse_int(raw.get("IMAP_PORT"), 993),
                "password": raw.get("PASSWORD", ""),
                "login_mode": raw.get("LOGIN_MODE", "password"),
                "enabled": _parse_bool(raw.get("ENABLED"), True),
                "folder": raw.get("FOLDER", "INBOX"),
                "use_ssl": _parse_bool(raw.get("USE_SSL"), True),
                "vip_senders": _parse_csv(raw.get("VIP_SENDERS")),
                "vip_domains": _parse_csv(raw.get("VIP_DOMAINS")),
                "whitelist_senders": _parse_csv(raw.get("WHITELIST_SENDERS")),
                "whitelist_domains": _parse_csv(raw.get("WHITELIST_DOMAINS")),
                "blacklist_senders": _parse_csv(raw.get("BLACKLIST_SENDERS")),
                "blacklist_domains": _parse_csv(raw.get("BLACKLIST_DOMAINS")),
            }
        )
    return accounts


def _load_accounts_from_json(env: dict[str, str]) -> list[dict[str, Any]]:
    raw = env.get("MAIL_ACCOUNTS_JSON", "").strip()
    if not raw:
        return []
    payload = json.loads(raw)
    if not isinstance(payload, list):
        raise ValueError("MAIL_ACCOUNTS_JSON 必须是 JSON 数组。")
    return [item for item in payload if isinstance(item, dict)]


def _build_account(raw: dict[str, Any]) -> AccountConfig:
    return AccountConfig(
        name=str(raw.get("name") or raw.get("NAME") or raw.get("email_address") or raw.get("EMAIL") or "mailbox"),
        email_address=str(raw.get("email_address") or raw.get("EMAIL") or "").strip(),
        username=str(raw.get("username") or raw.get("USERNAME") or raw.get("email_address") or raw.get("EMAIL") or "").strip(),
        imap_host=str(raw.get("imap_host") or raw.get("IMAP_HOST") or "").strip(),
        imap_port=int(raw.get("imap_port") or raw.get("IMAP_PORT") or 993),
        password=str(raw.get("password") or raw.get("PASSWORD") or ""),
        login_mode=str(raw.get("login_mode") or raw.get("LOGIN_MODE") or "password"),
        enabled=_parse_bool(raw.get("enabled"), True),
        folder=str(raw.get("folder") or raw.get("FOLDER") or "INBOX"),
        use_ssl=_parse_bool(raw.get("use_ssl"), True),
        vip_senders=_value_to_lower_list(raw.get("vip_senders", raw.get("VIP_SENDERS"))),
        vip_domains=_value_to_lower_list(raw.get("vip_domains", raw.get("VIP_DOMAINS"))),
        whitelist_senders=_value_to_lower_list(raw.get("whitelist_senders", raw.get("WHITELIST_SENDERS"))),
        whitelist_domains=_value_to_lower_list(raw.get("whitelist_domains", raw.get("WHITELIST_DOMAINS"))),
        blacklist_senders=_value_to_lower_list(raw.get("blacklist_senders", raw.get("BLACKLIST_SENDERS"))),
        blacklist_domains=_value_to_lower_list(raw.get("blacklist_domains", raw.get("BLACKLIST_DOMAINS"))),
    )


def build_account_from_form(payload: dict[str, Any]) -> AccountConfig:
    return _build_account(payload)


def merge_accounts(preferred: list[AccountConfig], secondary: list[AccountConfig]) -> list[AccountConfig]:
    merged: dict[str, AccountConfig] = {item.identity_key: item for item in secondary}
    for item in preferred:
        merged[item.identity_key] = item
    return list(merged.values())


def load_config(env_file: str | Path | None = None, allow_empty_accounts: bool = False) -> AppConfig:
    project_dir = Path(__file__).resolve().parent
    env_path = Path(env_file) if env_file else _default_env_path(project_dir)
    load_dotenv(dotenv_path=env_path, override=False)
    env = {key: value for key, value in os.environ.items()}

    raw_accounts = _load_accounts_from_json(env) + _scan_account_prefixes(env)
    seen_keys: set[tuple[str, str]] = set()
    accounts: list[AccountConfig] = []
    for raw in raw_accounts:
        account = _build_account(raw)
        if not account.email_address:
            continue
        key = (account.name.lower(), account.email_address.lower())
        if key in seen_keys:
            continue
        seen_keys.add(key)
        accounts.append(account)

    if not accounts and not allow_empty_accounts:
        raise ValueError("未检测到任何邮箱账户配置，请在 .env 中设置 MAIL_ACCOUNT_1_* 或 MAIL_ACCOUNTS_JSON。")

    local_data_root = env.get("LOCAL_AI_MAIL_DIGEST_DATA_ROOT", "").strip()
    if local_data_root:
        data_dir = Path(local_data_root).expanduser().resolve()
        export_dir = data_dir / "exports"
        database_default = str(data_dir / "mail_digest.db")
    else:
        data_dir = _resolve_path(project_dir, env.get("DATA_DIR"), "data")
        export_dir = _resolve_path(project_dir, env.get("EXPORT_DIR"), "exports")
        database_default = "data/mail_digest.db"
    data_dir.mkdir(parents=True, exist_ok=True)
    export_dir.mkdir(parents=True, exist_ok=True)

    priority_list = _parse_csv(env.get("MODEL_PRIORITY_LIST")) or [
        env.get("PRIMARY_MODEL", "qwen3.8:27b-q5"),
        env.get("FALLBACK_MODEL", "phi4:latest"),
    ]

    config = AppConfig(
        project_dir=project_dir,
        data_dir=data_dir,
        export_dir=export_dir,
        database_path=_resolve_path(
            project_dir,
            database_default if local_data_root else env.get("DATABASE_PATH"),
            database_default,
        ),
        rules_path=_resolve_path(project_dir, env.get("RULES_PATH"), "rules.yaml"),
        generated_rules_path=_resolve_path(project_dir, env.get("GENERATED_RULES_PATH"), "rules.generated.yaml"),
        env_path=env_path,
        timezone=env.get("APP_TIMEZONE", "Asia/Tokyo"),
        fetch_unread_only=_parse_bool(env.get("FETCH_UNREAD_ONLY"), True),
        scan_since_date=_parse_date(env.get("SCAN_SINCE_DATE")),
        max_email_body_chars=_parse_int(env.get("MAX_EMAIL_BODY_CHARS"), 4000),
        thread_group_window_minutes=_parse_int(env.get("THREAD_GROUP_WINDOW_MINUTES"), 180),
        p1_immediate_push=_parse_bool(env.get("P1_IMMEDIATE_PUSH"), True),
        daily_digest_hour=_parse_int(env.get("DAILY_DIGEST_HOUR"), 20),
        daily_digest_minute=_parse_int(env.get("DAILY_DIGEST_MINUTE"), 30),
        scan_interval_minutes=_parse_int(env.get("SCAN_INTERVAL_MINUTES"), 60),
        pause_when_process_running=_parse_bool(env.get("PAUSE_WHEN_PROCESS_RUNNING"), True),
        pause_process_names=_parse_csv(env.get("PAUSE_PROCESS_NAMES")),
        pause_check_interval_seconds=_parse_int(env.get("PAUSE_CHECK_INTERVAL_SECONDS"), 15),
        auto_apply_learned_rules=_parse_bool(env.get("AUTO_APPLY_LEARNED_RULES"), False),
        web_host=env.get("WEB_HOST", "127.0.0.1"),
        web_port=_parse_int(env.get("WEB_PORT"), 8765),
        model=ModelConfig(
            ollama_base_url=env.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/"),
            primary_model=env.get("PRIMARY_MODEL", "qwen3.8:27b-q5"),
            fallback_model=env.get("FALLBACK_MODEL", "phi4:latest"),
            priority_list=priority_list,
            timeout_seconds=_parse_int(env.get("MODEL_TIMEOUT_SECONDS"), 120),
            degrade_latency_seconds=_parse_float(env.get("MODEL_DEGRADE_LATENCY_SECONDS"), 12.0),
            use_strongest_available=_parse_bool(env.get("USE_STRONGEST_AVAILABLE"), True),
            busy_cpu_percent=_parse_float(env.get("MODEL_BUSY_CPU_PERCENT"), 75.0),
            busy_memory_percent=_parse_float(env.get("MODEL_BUSY_MEMORY_PERCENT"), 82.0),
            api_key=env.get("OLLAMA_API_KEY", "").strip(),
            api_key_header=env.get("OLLAMA_API_KEY_HEADER", "Authorization").strip() or "Authorization",
        ),
        telegram=TelegramConfig(
            bot_token=env.get("TELEGRAM_BOT_TOKEN", "").strip(),
            chat_id=env.get("TELEGRAM_CHAT_ID", "").strip(),
            parse_mode=env.get("TELEGRAM_PARSE_MODE", "HTML"),
            retry_count=_parse_int(env.get("TELEGRAM_RETRY_COUNT"), 3),
            retry_backoff_seconds=_parse_float(env.get("TELEGRAM_RETRY_BACKOFF_SECONDS"), 2.0),
        ),
        accounts=accounts,
        ui_lang=env.get("UI_LANG", "").strip().lower() if env.get("UI_LANG", "").strip().lower() in {"zh", "ja"} else "zh",
    )
    config.database_path.parent.mkdir(parents=True, exist_ok=True)
    config.generated_rules_path.parent.mkdir(parents=True, exist_ok=True)
    return config
