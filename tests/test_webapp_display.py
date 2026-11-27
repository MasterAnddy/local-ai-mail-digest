"""Tests for webapp display formatting: localtime filter, localized text/tags/actions,

and detail page readable rule hits and phishing reasons without unicode escapes.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader

from ui_i18n import (
    _HtmlLangValue,
    format_localtime,
    html_lang,
    register_jinja_filters,
    translator,
)

PROJECT_DIR = Path(__file__).resolve().parents[1]
TEMPLATES_DIR = PROJECT_DIR / "templates"


def test_localtime_filter_conversions() -> None:
    # 1. UTC ISO string converted to Asia/Tokyo (+9h)
    assert format_localtime("2026-10-29T05:53:35.042187+00:00", "Asia/Tokyo") == "2026-10-29 14:53"

    # 2. Naive ISO string treated as UTC, converted to Asia/Tokyo
    assert format_localtime("2026-10-29T05:53:35", "Asia/Tokyo") == "2026-10-29 14:53"

    # 3. Bad inputs returned unchanged
    assert format_localtime("not-a-valid-timestamp", "Asia/Tokyo") == "not-a-valid-timestamp"
    assert format_localtime("2026-99-99 99:99", "Asia/Tokyo") == "2026-99-99 99:99"
    assert format_localtime(None, "Asia/Tokyo") == ""
    assert format_localtime("", "Asia/Tokyo") == ""

    # 4. UTC timezone target
    assert format_localtime("2026-10-29T05:53:35.042187+00:00", "UTC") == "2026-10-29 05:53"


def test_detail_page_rendering_readable_rule_hits_and_localization() -> None:
    """Render detail.html via Jinja Environment with registered filters and a sample email dict.

    Assert:
    - No '\\u' unicode escapes appear in rendered HTML.
    - For ja: Japanese reason text, action, tags, table headers, and localized time appear.
    - For zh: Chinese reason text, action, tags, table headers, and localized time appear.
    """
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=True)

    sample_email = {
        "email_id": 42,
        "subject": "Invoice #INV-2026-891: Payment Due Tomorrow",
        "sender_name": "Sample Cloud Billing",
        "sender_email": "billing@cloud.example.org",
        "account_name": "demo_work",
        "account_email": "work@example.com",
        "received_at": "2026-10-29T05:53:35.042187+00:00",
        "importance_level": "P1",
        "score": 85,
        "phishing_risk": "high",
        "reason": "命中关键词 invoice、payment；邮件中出现明确截止时间或尽快处理提示",
        "action_suggestion": "立即处理",
        "source": "rules",
        "model_name": None,
        "category_tags": ["付款", "紧急"],
        "rule_hits": [
            {
                "hit_type": "keyword",
                "hit_value": "invoice、payment",
                "weight": 16.0,
                "reason": "命中关键词 invoice、payment",
            },
            {
                "hit_type": "deadline",
                "hit_value": "due tomorrow",
                "weight": 15.0,
                "reason": "邮件中出现明确截止时间或尽快处理提示",
            },
        ],
        "phishing_reasons": [
            "Reply-To 域名与发件域名不一致",
            "正文链接跳转到非发件域名 paypa1-security.test",
        ],
        "body_text": "Please review the attached invoice.",
        "body_preview": "Please review the attached invoice.",
    }

    # 1. Test Japanese rendering
    env.globals["t"] = translator("ja")
    env.globals["ui_lang"] = "ja"
    env.globals["html_lang"] = _HtmlLangValue(html_lang("ja"))
    register_jinja_filters(env, ui_lang="ja", timezone_name="Asia/Tokyo")

    template = env.get_template("detail.html")
    rendered_ja = template.render(email=sample_email)

    # Must NOT have raw unicode escapes like \u547d
    assert "\\u" not in rendered_ja

    # Localized time in JST (+9)
    assert "2026-10-29 14:53" in rendered_ja

    # Localized action and tags
    assert "即対応" in rendered_ja
    assert "支払い" in rendered_ja
    assert "緊急" in rendered_ja

    # Localized reasons
    assert "キーワード一致：invoice、payment" in rendered_ja
    assert "明確な期限または至急対応の表現あり" in rendered_ja
    assert "Reply-To のドメインが送信元ドメインと一致しない" in rendered_ja
    assert "本文リンクの遷移先が送信元ドメインと異なる（paypa1-security.test）" in rendered_ja

    # Table headers for rule hits
    assert "種別" in rendered_ja
    assert "一致値" in rendered_ja
    assert "ウェイト" in rendered_ja
    assert "理由" in rendered_ja

    # 2. Test Chinese rendering
    env.globals["t"] = translator("zh")
    env.globals["ui_lang"] = "zh"
    env.globals["html_lang"] = _HtmlLangValue(html_lang("zh"))
    register_jinja_filters(env, ui_lang="zh", timezone_name="Asia/Tokyo")

    rendered_zh = template.render(email=sample_email)

    assert "\\u" not in rendered_zh

    # Localized time in JST (+9)
    assert "2026-10-29 14:53" in rendered_zh

    # Original Chinese reasons and action preserved
    assert "命中关键词 invoice、payment" in rendered_zh
    assert "邮件中出现明确截止时间或尽快处理提示" in rendered_zh
    assert "Reply-To 域名与发件域名不一致" in rendered_zh
    assert "正文链接跳转到非发件域名 paypa1-security.test" in rendered_zh
    assert "立即处理" in rendered_zh
    assert "付款" in rendered_zh
    assert "紧急" in rendered_zh

    # Table headers in Chinese
    assert "类型" in rendered_zh
    assert "命中值" in rendered_zh
    assert "权重" in rendered_zh
    assert "原因" in rendered_zh


def test_detail_page_empty_rule_hits_and_phishing_reasons() -> None:
    """Ensure detail.html handles empty rule_hits and phishing_reasons gracefully."""
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=True)
    env.globals["t"] = translator("ja")
    env.globals["ui_lang"] = "ja"
    env.globals["html_lang"] = _HtmlLangValue(html_lang("ja"))
    register_jinja_filters(env, ui_lang="ja", timezone_name="Asia/Tokyo")

    empty_email = {
        "email_id": 99,
        "subject": "Simple notification",
        "sender_name": "Service",
        "sender_email": "service@example.com",
        "account_name": "demo_work",
        "account_email": "work@example.com",
        "received_at": "2026-10-29T10:00:00+00:00",
        "importance_level": "P3",
        "score": 30,
        "phishing_risk": "low",
        "reason": "メール情報が限られるため、安全策として通常通知に分類",
        "action_suggestion": "可以忽略",
        "source": "manual",
        "model_name": None,
        "category_tags": ["通知"],
        "rule_hits": [],
        "phishing_reasons": [],
        "body_text": "Nothing special.",
        "body_preview": "Nothing special.",
    }

    template = env.get_template("detail.html")
    rendered = template.render(email=empty_email)
    assert "\\u" not in rendered
    assert "対応不要" in rendered
    assert "なし" in rendered
