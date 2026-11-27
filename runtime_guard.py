from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from typing import Callable

import psutil

LOGGER = logging.getLogger(__name__)


def _normalize_process_name(name: str) -> str:
    normalized = name.strip().casefold()
    return normalized[:-4] if normalized.endswith(".exe") else normalized


def find_running_processes(process_names: Sequence[str]) -> list[str]:
    wanted = {_normalize_process_name(name) for name in process_names if name.strip()}
    if not wanted:
        return []

    running: set[str] = set()
    for process in psutil.process_iter(["name"]):
        try:
            name = str(process.info.get("name") or "").strip()
            if name and _normalize_process_name(name) in wanted:
                running.add(name)
        except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
            continue
    return sorted(running, key=str.casefold)


def wait_for_paused_processes(
    process_names: Sequence[str],
    check_interval_seconds: int = 15,
    on_pause: Callable[[], None] | None = None,
) -> None:
    interval = max(1, check_interval_seconds)
    paused = False

    while True:
        running = find_running_processes(process_names)
        if not running:
            if paused:
                LOGGER.info("受保护程序已退出，继续邮件扫描。")
            return

        if not paused:
            LOGGER.warning(
                "检测到受保护程序正在运行，暂停邮件 AI 分类: %s；每 %s 秒检查一次。",
                ", ".join(running),
                interval,
            )
            paused = True
            if on_pause is not None:
                try:
                    on_pause()
                except Exception:  # noqa: BLE001
                    LOGGER.exception("暂停扫描时释放本地模型失败，将继续等待受保护程序退出。")
        time.sleep(interval)
