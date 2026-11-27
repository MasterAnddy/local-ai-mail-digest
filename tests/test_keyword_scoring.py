"""Unit tests for the keyword matching and group-scoring changes."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from models import EmailMessage  # noqa: E402
from rules_engine import group_weight, keyword_matches, summarise_matches  # noqa: E402


# ------------------------------------------------------------ word boundaries


@pytest.mark.parametrize(
    ("keyword", "text", "expected"),
    [
        # the false positives measured in review
        ("sale", "sales@partner.co.jp", False),
        ("sale", "Salesforce 帳號權限", False),
        ("sale", "wholesale prices", False),
        ("like", "Someone liked your post", False),
        ("like", "That seems unlikely", False),
        ("follow", "You are following this repository", False),
        # ...without breaking the true positives
        ("sale", "Weekly Sale: 50% off", True),
        ("like", "I like this proposal", True),
        ("follow", "Follow up when you can", True),
        ("follow-up", "sending a follow-up email", True),
        ("weekly news", "our weekly news digest", True),
        # keywords ending in a non-word character keep substring behaviour
        ("hr@", "hr@company.com", True),
        # CJK has no word boundaries to anchor on, so it stays substring
        ("面试", "面试邀请：面试日程确认", True),
        ("付款", "本月付款失败", True),
        ("", "anything", False),
    ],
)
def test_keyword_matches(keyword: str, text: str, expected: bool) -> None:
    assert keyword_matches(keyword, text) is expected


def test_keyword_matching_is_case_insensitive() -> None:
    assert keyword_matches("interview", "INTERVIEW invitation")
    assert keyword_matches("ASAP", "please reply asap")


def test_regex_metacharacters_in_keywords_are_literal() -> None:
    assert keyword_matches("c++", "we use c++ here")
    assert not keyword_matches("a.c", "abc")


# ------------------------------------------------------------- group scoring


def test_group_weight_sum_mode_matches_old_behaviour() -> None:
    assert group_weight(-22, 4, "sum", 0.5, 2.0) == pytest.approx(-88)
    assert group_weight(16, 3, "sum", 0.5, 2.0) == pytest.approx(48)


def test_group_weight_group_max_counts_once() -> None:
    assert group_weight(-22, 4, "group_max", 0.5, 2.0) == pytest.approx(-22)
    assert group_weight(16, 1, "group_max", 0.5, 2.0) == pytest.approx(16)


def test_group_weight_diminishing_rewards_but_caps() -> None:
    assert group_weight(16, 1, "diminishing", 0.5, 2.0) == pytest.approx(16)
    assert group_weight(16, 2, "diminishing", 0.5, 2.0) == pytest.approx(24)
    assert group_weight(16, 3, "diminishing", 0.5, 2.0) == pytest.approx(32)
    # capped at 2x no matter how many more match
    assert group_weight(16, 9, "diminishing", 0.5, 2.0) == pytest.approx(32)
    assert group_weight(-22, 9, "diminishing", 0.5, 2.0) == pytest.approx(-44)


def test_group_weight_zero_hits_scores_nothing() -> None:
    for mode in ("sum", "group_max", "diminishing"):
        assert group_weight(16, 0, mode, 0.5, 2.0) == 0.0


def test_summarise_matches_is_readable() -> None:
    assert summarise_matches(["a", "b"]) == "a、b"
    assert summarise_matches(["a", "b", "c", "d"]) == "a、b、c 等 4 个"


# ------------------------------------------------------- classification text


def _message(**overrides) -> EmailMessage:
    payload = dict(
        account_name="m", account_email="me@x.com", uid="1", message_id="<1>", thread_key="t",
        subject="subject", normalized_subject="subject", sender_name="Sender",
        sender_email="sales@partner.co.jp", sender_domain="partner.co.jp", reply_to="",
        to_addresses=[], cc_addresses=[], sent_at=None, received_at=datetime.now(timezone.utc),
        body_text="body", body_preview="body", body_hash="h",
    )
    payload.update(overrides)
    return EmailMessage(**payload)


def test_classification_text_excludes_sender_address() -> None:
    message = _message()
    assert "sales@partner.co.jp" in message.searchable_text()
    assert "sales@partner.co.jp" not in message.classification_text()


def test_classification_text_keeps_the_content_fields() -> None:
    message = _message(subject="面试邀请", sender_name="採用担当", body_text="请确认日程")
    text = message.classification_text()
    for fragment in ("面试邀请", "採用担当", "请确认日程"):
        assert fragment in text


def test_learned_keywords_split_positive_and_negative_groups(tmp_path: Path) -> None:
    from config import AccountConfig
    from models import PhishingAssessment
    from rules_engine import RulesEngine

    generated = tmp_path / "rules.generated.yaml"
    generated.write_text(
        "global:\n"
        "  keyword_weights:\n"
        "    kw_pos: 8\n"
        "    kw_neg1: -6\n"
        "    kw_neg2: -5\n"
        "account_overrides: {}\n",
        encoding="utf-8",
    )
    engine = RulesEngine(PROJECT_DIR / "rules.yaml", generated)
    account = AccountConfig(name="m", email_address="me@x.com", username="me", imap_host="imap.x.com")
    message = _message(subject="kw_pos", body_text="kw_neg1 kw_neg2", body_preview="kw_neg1 kw_neg2")
    result = engine.classify(message, account, PhishingAssessment(risk="low", score=0))
    learned = [hit for hit in result.rule_hits if hit.hit_type == "generated_keyword"]
    assert [hit.weight for hit in learned] == [8.0, -9.0]
    assert sum(hit.weight for hit in learned) < 0

