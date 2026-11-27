from __future__ import annotations

import os
from pathlib import Path

from config import load_config
from main import bootstrap, configure_logging


def prompt(label: str, default: str = "", secret: bool = False) -> str:
    suffix = f" [{default}]" if default else ""
    value = input(f"{label}{suffix}: ").strip()
    return value or default


def upsert_env_value(content: str, key: str, value: str) -> str:
    lines = content.splitlines()
    target = f"{key}="
    replaced = False
    for index, line in enumerate(lines):
        if line.startswith(target):
            lines[index] = f"{key}={value}"
            replaced = True
            break
    if not replaced:
        lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def main() -> int:
    configure_logging()
    project_dir = Path(__file__).resolve().parent
    configured_env = os.getenv("LOCAL_AI_MAIL_DIGEST_ENV", "").strip()
    env_path = Path(configured_env) if configured_env else (project_dir / ".env")
    example_path = project_dir / ".env.example"
    if not env_path.exists():
        env_path.parent.mkdir(parents=True, exist_ok=True)
        env_path.write_text(example_path.read_text(encoding="utf-8"), encoding="utf-8")

    content = env_path.read_text(encoding="utf-8")
    print("首次配置向导")
    print("如果你使用本地 Ollama，通常不需要填写 LLM API Key。")
    telegram_token = prompt("Telegram Bot Token")
    telegram_chat_id = prompt("Telegram Chat ID")
    ollama_base_url = prompt("Ollama Base URL", "http://127.0.0.1:11434")
    ollama_api_key = prompt("LLM API Key（可留空）", "")
    primary_model = prompt("PRIMARY_MODEL", "qwen3.8:27b-q5")
    fallback_model = prompt("FALLBACK_MODEL", "phi4:latest")

    content = upsert_env_value(content, "TELEGRAM_BOT_TOKEN", telegram_token)
    content = upsert_env_value(content, "TELEGRAM_CHAT_ID", telegram_chat_id)
    content = upsert_env_value(content, "OLLAMA_BASE_URL", ollama_base_url)
    content = upsert_env_value(content, "OLLAMA_API_KEY", ollama_api_key)
    content = upsert_env_value(content, "PRIMARY_MODEL", primary_model)
    content = upsert_env_value(content, "FALLBACK_MODEL", fallback_model)
    env_path.write_text(content, encoding="utf-8")

    config = load_config(env_path, allow_empty_accounts=True)
    services = bootstrap(config)
    services.storage.init_db()
    print("")
    print("基础配置已完成。")
    print("下一步：")
    print("1. 运行 python main.py web")
    print("2. 打开 http://127.0.0.1:8765/accounts 添加邮箱账户")
    print("3. 再运行 python main.py scan 或 python main.py daily-run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
