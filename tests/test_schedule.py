from __future__ import annotations

from datetime import datetime

from main import build_scheduled_digest_plan


def test_build_scheduled_digest_plan_for_morning_and_evening() -> None:
    now = datetime(2026, 4, 3, 20, 30)

    morning = build_scheduled_digest_plan("morning", now)
    evening = build_scheduled_digest_plan("evening", now)

    assert morning == ("晨报 2026-04-02", "2026-04-02", "2026-04-02")
    assert evening == ("晚报 2026-04-03", "2026-04-03", "2026-04-03")
