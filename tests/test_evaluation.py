from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from classifier import EmailClassifier
from config import AccountConfig
from evaluation import LEVELS, ConfusionMatrix, Evaluator, format_report_text, report_to_json
from models import AttachmentInfo, ClassificationResult, EmailMessage
from rules_engine import RulesEngine
from storage import Storage

PROJECT_DIR = Path(__file__).resolve().parents[1]


def make_message(subject: str, body: str, sender: str, uid: str) -> EmailMessage:
    return EmailMessage(
        account_name="main",
        account_email="me@example.com",
        uid=uid,
        message_id=f"<{uid}@local>",
        thread_key=f"t{uid}",
        subject=subject,
        normalized_subject=subject,
        sender_name="Sender",
        sender_email=sender,
        sender_domain=sender.split("@")[-1],
        reply_to="",
        to_addresses=["me@example.com"],
        cc_addresses=[],
        sent_at=datetime.now(timezone.utc) - timedelta(days=30),
        received_at=datetime.now(timezone.utc) - timedelta(days=30),
        body_text=body,
        body_preview=body[:280],
        body_hash=f"hash-{uid}",
        has_html=False,
        links=["https://example.com/a"],
        attachments=[AttachmentInfo("spec.pdf", "application/pdf", 10)],
    )


class StubRouter:
    """Model router that never answers, so classify() falls back to rules."""

    def infer(self, messages):  # noqa: ANN001, ANN201
        return None

    def unload_configured_models(self) -> None:
        return None


@pytest.fixture()
def wired(tmp_path: Path):
    storage = Storage(tmp_path / "eval.db")
    storage.init_db()
    account = AccountConfig(
        name="main",
        email_address="me@example.com",
        username="me",
        imap_host="imap.example.com",
    )
    account_id = storage.upsert_account(account)
    rules_engine = RulesEngine(PROJECT_DIR / "rules.yaml", PROJECT_DIR / "rules.generated.yaml")
    classifier = EmailClassifier(rules_engine, StubRouter())
    return storage, account, account_id, classifier


def seed(storage: Storage, account_id: int, message: EmailMessage, level: str, risk: str = "low") -> int:
    email_id, _ = storage.save_email(account_id, message)
    storage.save_classification(
        email_id,
        ClassificationResult(
            importance_level=level,
            score=50,
            reason="seeded",
            action_suggestion={"P1": "立即处理", "P2": "今天查看", "P3": "可以忽略"}[level],
            phishing_risk=risk,
            category_tags=["通知"],
            source="rules",
        ),
    )
    return email_id


# ------------------------------------------------------------------ models


def test_from_metadata_roundtrip() -> None:
    message = make_message("面试邀请", "请确认日程", "hr@company.com", "1")
    restored = EmailMessage.from_metadata(message.to_metadata())
    assert restored.subject == message.subject
    assert restored.sender_domain == "company.com"
    assert restored.received_at == message.received_at
    assert restored.sent_at == message.sent_at
    assert [item.filename for item in restored.attachments] == ["spec.pdf"]
    assert restored.searchable_text() == message.searchable_text()


def test_from_metadata_tolerates_missing_and_extra_fields() -> None:
    payload = make_message("s", "b", "a@b.com", "9").to_metadata()
    payload["unexpected_field"] = "ignored"
    payload["sent_at"] = None
    payload["attachments"] = []
    restored = EmailMessage.from_metadata(payload)
    assert restored.sent_at is None
    assert restored.received_at is not None
    assert restored.attachments == []


# ---------------------------------------------------------- ConfusionMatrix


def test_confusion_matrix_metrics_hand_checked() -> None:
    matrix = ConfusionMatrix(LEVELS)
    # truth P1 predicted P1 twice, truth P1 predicted P2 once
    matrix.add("P1", "P1")
    matrix.add("P1", "P1")
    matrix.add("P1", "P2")
    # truth P2 predicted P2 once, truth P2 predicted P1 once
    matrix.add("P2", "P2")
    matrix.add("P2", "P1")
    assert matrix.total == 5
    assert matrix.correct == 3
    assert matrix.accuracy == pytest.approx(3 / 5)
    assert matrix.support("P1") == 3
    assert matrix.recall("P1") == pytest.approx(2 / 3)
    assert matrix.predicted_count("P1") == 3
    assert matrix.precision("P1") == pytest.approx(2 / 3)
    assert matrix.f1("P1") == pytest.approx(2 / 3)
    assert matrix.recall("P3") is None
    assert matrix.precision("P3") is None


def test_confusion_matrix_counts_unknown_labels() -> None:
    matrix = ConfusionMatrix(LEVELS)
    matrix.add("P1", "P9")
    matrix.add(None, "P1")
    assert matrix.total == 0
    assert matrix.unknown == 2


# ------------------------------------------------------------------ storage


def test_correction_labels_use_earliest_original_and_latest_corrected(wired) -> None:
    storage, _account, account_id, _classifier = wired
    email_id = seed(storage, account_id, make_message("s", "b", "a@b.com", "1"), "P3")
    storage.apply_manual_correction(email_id, "P2", "low", note="first pass")
    storage.apply_manual_correction(email_id, "P1", "medium", note="second pass")

    labels = storage.list_correction_labels()
    assert len(labels) == 1
    row = labels[0]
    assert row["recorded_level"] == "P3"      # what the system originally said
    assert row["truth_level"] == "P1"         # the human's final answer
    assert row["truth_phishing"] == "medium"


def test_accepted_labels_exclude_corrected_and_recent(wired) -> None:
    storage, _account, account_id, _classifier = wired
    corrected = seed(storage, account_id, make_message("s1", "b", "a@b.com", "1"), "P3")
    storage.apply_manual_correction(corrected, "P1", "low")
    seed(storage, account_id, make_message("s2", "b", "c@d.com", "2"), "P2")

    fresh = storage.list_accepted_labels(min_age_days=0)
    ids = {row["email_id"] for row in fresh}
    assert corrected not in ids, "被修正过的邮件不该出现在弱标注集里"
    assert len(ids) == 1

    assert storage.list_accepted_labels(min_age_days=1) == [], "刚分类的邮件不该进入回归集"


def test_classification_distribution(wired) -> None:
    storage, _account, account_id, _classifier = wired
    seed(storage, account_id, make_message("s1", "b", "a@b.com", "1"), "P1", "high")
    seed(storage, account_id, make_message("s2", "b", "c@d.com", "2"), "P3")
    distribution = storage.classification_distribution()
    assert distribution["levels"] == {"P1": 1, "P3": 1}
    assert distribution["phishing_risks"] == {"high": 1, "low": 1}


def test_account_map_returns_config_by_id(wired) -> None:
    storage, account, account_id, _classifier = wired
    mapping = storage.account_map()
    assert account_id in mapping
    assert mapping[account_id].email_address == account.email_address


# ---------------------------------------------------------------- evaluator


def test_evaluator_buckets_fixed_and_still_wrong(wired) -> None:
    storage, _account, account_id, classifier = wired

    # 面试邮件：规则引擎会判 P1，人工也认为 P1 -> 之前判 P3 被修正 => fixed
    interview = make_message("面试邀请：日程确认", "诚邀您参加面试，请确认日程。", "hr@company.com", "1")
    interview_id = seed(storage, account_id, interview, "P3")
    storage.apply_manual_correction(interview_id, "P1", "low")

    # 促销邮件：规则引擎会判 P3，人工认为 P1（罕见但可能）=> still_wrong
    promo = make_message("Limited sale discount promo", "unsubscribe here, big sale today", "news@shop.com", "2")
    promo_id = seed(storage, account_id, promo, "P2")
    storage.apply_manual_correction(promo_id, "P1", "low")

    evaluator = Evaluator(storage, classifier, use_model=False)
    report = evaluator.evaluate(include_accepted=False)

    corrections = report["corrections"]
    assert corrections["sample_size"] == 2
    assert corrections["skipped"] == 0
    fixed_ids = {item.email_id for item in corrections["fixed"]}
    still_wrong_ids = {item.email_id for item in corrections["still_wrong"]}
    assert interview_id in fixed_ids
    assert promo_id in still_wrong_ids
    assert corrections["level"]["replay"].total == 2
    assert corrections["level"]["recorded"].total == 2


def test_evaluator_reports_regression_flips(wired) -> None:
    storage, _account, account_id, classifier = wired
    # 存进去时人为标成 P1，但规则引擎其实判 P3 -> 应该被算成 flip
    promo = make_message("Limited sale discount promo", "unsubscribe, sale today", "news@shop.com", "1")
    seed(storage, account_id, promo, "P1")

    evaluator = Evaluator(storage, classifier, use_model=False)
    report = evaluator.evaluate(include_accepted=True, accepted_min_age_days=0)
    accepted = report["accepted"]
    assert accepted["sample_size"] == 1
    assert len(accepted["flips"]) == 1
    assert accepted["flips"][0].predicted_level == "P3"


def test_evaluator_skips_unrestorable_rows(wired, monkeypatch) -> None:
    storage, _account, account_id, classifier = wired
    email_id = seed(storage, account_id, make_message("s", "b", "a@b.com", "1"), "P3")
    storage.apply_manual_correction(email_id, "P1", "low")

    original = storage.list_correction_labels

    def broken(*args, **kwargs):  # noqa: ANN002, ANN003, ANN201
        rows = original(*args, **kwargs)
        for row in rows:
            row["metadata_json"] = "{not json"
        return rows

    monkeypatch.setattr(storage, "list_correction_labels", broken)
    evaluator = Evaluator(storage, classifier, use_model=False)
    report = evaluator.evaluate(include_accepted=False)
    assert report["corrections"]["sample_size"] == 0
    assert report["corrections"]["skipped"] == 1


def test_evaluator_handles_empty_database(wired) -> None:
    storage, _account, _account_id, classifier = wired
    evaluator = Evaluator(storage, classifier, use_model=False)
    report = evaluator.evaluate()
    assert report["corrections"]["sample_size"] == 0
    text = format_report_text(report)
    assert "还没有任何人工修正记录" in text
    payload = report_to_json(report)
    assert payload["corrections"]["sample_size"] == 0


def test_report_rendering_is_serialisable(wired) -> None:
    import json

    storage, _account, account_id, classifier = wired
    email_id = seed(storage, account_id, make_message("面试邀请", "请确认面试日程", "hr@company.com", "1"), "P3")
    storage.apply_manual_correction(email_id, "P1", "low")

    evaluator = Evaluator(storage, classifier, use_model=False)
    report = evaluator.evaluate(accepted_min_age_days=0)
    text = format_report_text(report)
    assert "邮件分类评估报告" in text
    assert "accuracy" in text
    json.dumps(report_to_json(report), ensure_ascii=False)


def test_use_model_path_calls_full_classifier(wired) -> None:
    storage, _account, account_id, classifier = wired
    email_id = seed(storage, account_id, make_message("面试邀请", "请确认面试日程", "hr@company.com", "1"), "P3")
    storage.apply_manual_correction(email_id, "P1", "low")

    calls: list[str] = []
    original_classify = classifier.classify

    def spy(message, account):  # noqa: ANN001, ANN201
        calls.append(message.subject)
        return original_classify(message, account)

    classifier.classify = spy  # type: ignore[method-assign]
    evaluator = Evaluator(storage, classifier, use_model=True)
    evaluator.evaluate(include_accepted=False)
    assert calls == ["面试邀请"]


# --------------------------------------------------------------------- CLI


def test_scan_accepts_reclassify_flag() -> None:
    from main import build_parser

    parser = build_parser()
    args = parser.parse_args(["scan", "--reclassify"])
    assert args.reclassify is True
    assert parser.parse_args(["scan"]).reclassify is False


def test_evaluate_subcommand_exists() -> None:
    from main import build_parser

    parser = build_parser()
    args = parser.parse_args(["evaluate", "--days", "30", "--json"])
    assert args.command == "evaluate"
    assert args.days == 30
    assert args.json is True
    assert args.with_model is False


def test_evaluate_json_stdout_is_pure_json(tmp_path: Path) -> None:
    """`evaluate --json` must be pipeable: logs go to stderr, stdout is JSON only."""
    import json
    import os
    import subprocess

    project_dir = PROJECT_DIR
    db_path = tmp_path / "cli.db"
    storage = Storage(db_path)
    storage.init_db()
    account_id = storage.upsert_account(
        AccountConfig(name="main", email_address="me@example.com", username="me", imap_host="imap.example.com")
    )
    email_id = seed(storage, account_id, make_message("面试邀请", "请确认面试日程", "hr@company.com", "1"), "P3")
    storage.apply_manual_correction(email_id, "P1", "low")

    env_file = tmp_path / "cli.env"
    env_file.write_text(
        f"DATABASE_PATH={db_path}\nTELEGRAM_BOT_TOKEN=\nTELEGRAM_CHAT_ID=\n"
        "OLLAMA_BASE_URL=http://127.0.0.1:1\nPAUSE_WHEN_PROCESS_RUNNING=false\n",
        encoding="utf-8",
    )

    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, "main.py", "--env-file", str(env_file), "evaluate", "--json", "--no-accepted"],
        cwd=str(project_dir), capture_output=True, text=True, encoding="utf-8", env=env,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)  # must not raise
    assert payload["corrections"]["sample_size"] == 1
    assert payload["mode"] == "rules-only"
