"""Regression gate for the rule layer.

Loads the labelled cases in fixtures/classification_cases.yaml and runs them
through the rules engine with no model involved, so the result is deterministic.

These cases are synthetic. The pass rate is NOT an accuracy estimate for any
real inbox — it is a gate that fails when a rule change reintroduces a defect
that was already measured and fixed. Real accuracy comes from
`python main.py evaluate` against your own corrections.
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
import yaml

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from config import AccountConfig  # noqa: E402
from models import AttachmentInfo, EmailMessage  # noqa: E402
from phishing_detector import PhishingDetector  # noqa: E402
from rules_engine import RulesEngine  # noqa: E402

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "classification_cases.yaml"


def load_cases() -> list[dict[str, Any]]:
    payload = yaml.safe_load(FIXTURE_PATH.read_text(encoding="utf-8"))
    return payload["cases"]


def build_account(case: dict[str, Any]) -> AccountConfig:
    return AccountConfig(
        name="main",
        email_address="me@example.com",
        username="me",
        imap_host="imap.example.com",
        vip_senders=list(case.get("account_vip_senders") or []),
        vip_domains=list(case.get("account_vip_domains") or []),
        whitelist_senders=list(case.get("account_whitelist_senders") or []),
        blacklist_senders=list(case.get("account_blacklist_senders") or []),
    )


def build_message(case: dict[str, Any]) -> EmailMessage:
    sender = case["sender"]
    body = str(case.get("body") or "").strip()
    links = list(case.get("links") or [])
    stamp = datetime.now(timezone.utc)
    return EmailMessage(
        account_name="main",
        account_email="me@example.com",
        uid=case["id"],
        message_id=f"<{case['id']}@local>",
        thread_key=case["id"],
        subject=str(case.get("subject") or ""),
        normalized_subject=str(case.get("subject") or ""),
        sender_name=str(case.get("sender_name") or sender.split("@")[0]),
        sender_email=sender,
        sender_domain=sender.split("@")[-1],
        reply_to=str(case.get("reply_to") or ""),
        to_addresses=["me@example.com"],
        cc_addresses=[],
        sent_at=stamp,
        received_at=stamp,
        body_text=body,
        body_preview=body[:280],
        body_hash=f"hash-{case['id']}",
        has_html=bool(links),
        links=links,
        attachments=[
            AttachmentInfo(name, "application/octet-stream", 10)
            for name in (case.get("attachments") or [])
        ],
    )


def classify_case(case: dict[str, Any]) -> dict[str, Any]:
    engine = RulesEngine(PROJECT_DIR / "rules.yaml", PROJECT_DIR / "rules.generated.yaml")
    detector = PhishingDetector()
    account = build_account(case)
    message = build_message(case)
    rules = engine.merge_for_account(account)
    phishing = detector.assess(message, account, rules)
    result = engine.classify(message, account, phishing)
    return {
        "level": result.importance_level,
        "phishing": phishing.risk,
        "score": result.score,
        "tags": list(result.category_tags),
        "hits": [f"{hit.hit_value}({hit.weight:+g})" for hit in result.rule_hits],
    }


def case_failures(case: dict[str, Any], outcome: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    expected_level = case.get("expect_level")
    if expected_level and outcome["level"] != expected_level:
        problems.append(f"level 应为 {expected_level}，实际 {outcome['level']} (score={outcome['score']})")
    expected_phishing = case.get("expect_phishing")
    if expected_phishing and outcome["phishing"] != expected_phishing:
        problems.append(f"phishing 应为 {expected_phishing}，实际 {outcome['phishing']}")
    return problems


def summarise() -> dict[str, Any]:
    """Run every case and return a plain summary (used by the verification script)."""
    rows = []
    for case in load_cases():
        outcome = classify_case(case)
        problems = case_failures(case, outcome)
        rows.append({
            "id": case["id"],
            "guards": case.get("guards", ""),
            "known_gap": case.get("known_gap"),
            "passed": not problems,
            "problems": problems,
            **outcome,
        })
    hard = [row for row in rows if not row["known_gap"]]
    return {
        "rows": rows,
        "total": len(rows),
        "passed": sum(1 for row in rows if row["passed"]),
        "hard_total": len(hard),
        "hard_passed": sum(1 for row in hard if row["passed"]),
        "known_gaps": [row for row in rows if row["known_gap"]],
    }


def _params():
    params = []
    for case in load_cases():
        marks = []
        if case.get("known_gap"):
            marks.append(pytest.mark.xfail(reason=case["known_gap"], strict=False))
        params.append(pytest.param(case, id=case["id"], marks=marks))
    return params


@pytest.mark.parametrize("case", _params())
def test_rule_layer_classification(case: dict[str, Any]) -> None:
    outcome = classify_case(case)
    problems = case_failures(case, outcome)
    assert not problems, (
        f"\n用例: {case['id']}\n守护: {case.get('guards', '')}\n"
        + "\n".join(f"  - {item}" for item in problems)
        + f"\n  规则命中: {', '.join(outcome['hits']) or '无'}\n  标签: {outcome['tags']}"
    )


def test_fixture_file_is_well_formed() -> None:
    cases = load_cases()
    assert cases, "fixture 不能为空"
    identifiers = [case["id"] for case in cases]
    assert len(identifiers) == len(set(identifiers)), "用例 id 必须唯一"
    for case in cases:
        assert case.get("guards"), f"{case['id']} 缺少 guards 说明"
        assert case.get("expect_level") or case.get("expect_phishing"), f"{case['id']} 没有任何断言"
        assert case.get("sender"), f"{case['id']} 缺少发件人"
