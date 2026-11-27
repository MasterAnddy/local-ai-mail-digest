from __future__ import annotations

import re
from dataclasses import fields
from pathlib import Path
from typing import Any

import pytest
from jinja2 import Environment, FileSystemLoader

from config import AppConfig, load_config
from demo_mode import build_demo_config
from ui_i18n import (
    MESSAGES,
    SUPPORTED_LANGS,
    _HtmlLangValue,
    format_localtime,
    html_lang,
    localize_action,
    localize_tag,
    localize_text,
    register_jinja_filters,
    translator,
)

PROJECT_DIR = Path(__file__).resolve().parents[1]
TEMPLATES_DIR = PROJECT_DIR / "templates"


def test_messages_key_set_equality_and_templates_coverage() -> None:
    """Verify that MESSAGES['zh'] and MESSAGES['ja'] have the exact same keys,

    and that every t(...) key in templates/*.html exists in both dictionaries.
    """
    assert "zh" in MESSAGES
    assert "ja" in MESSAGES
    zh_keys = set(MESSAGES["zh"].keys())
    ja_keys = set(MESSAGES["ja"].keys())

    assert zh_keys == ja_keys, f"Key mismatch between zh and ja: {zh_keys ^ ja_keys}"

    template_files = sorted(TEMPLATES_DIR.glob("*.html"))
    assert template_files, f"No html templates found in {TEMPLATES_DIR}"

    pattern = re.compile(r't\(\s*["\']([^"\']+)["\']\s*\)')
    found_keys: set[str] = set()

    for template_file in template_files:
        content = template_file.read_text(encoding="utf-8")
        keys = set(pattern.findall(content))
        assert keys, f"No translation keys found in {template_file.name}"
        found_keys.update(keys)

    # Every key extracted from templates must exist in both dictionaries
    for key in found_keys:
        assert key in MESSAGES["zh"], f"Key '{key}' found in templates missing from MESSAGES['zh']"
        assert key in MESSAGES["ja"], f"Key '{key}' found in templates missing from MESSAGES['ja']"


def test_translator_fallback_and_unknown_key() -> None:
    """Verify translator behavior with fallback languages and unknown keys."""
    # Unknown language falls back to zh
    t_unknown = translator("xx")
    assert t_unknown("nav.history") == MESSAGES["zh"]["nav.history"]

    # Unknown key returns the key itself
    assert t_unknown("nonexistent.key.123") == "nonexistent.key.123"

    # Known language translates properly
    t_ja = translator("ja")
    assert t_ja("nav.history") == MESSAGES["ja"]["nav.history"]
    assert t_ja("nonexistent.key.456") == "nonexistent.key.456"

    # None falls back to zh
    t_none = translator(None)
    assert t_none("nav.history") == MESSAGES["zh"]["nav.history"]


def test_html_lang() -> None:
    """Verify html_lang helper outputs standard language tags."""
    assert html_lang("zh") == "zh-CN"
    assert html_lang("ja") == "ja"
    assert html_lang("JA") == "ja"
    assert html_lang("fr") == "zh-CN"
    assert html_lang(None) == "zh-CN"
    assert html_lang("") == "zh-CN"

    # _HtmlLangValue behaves as both str and callable
    val = _HtmlLangValue("zh-CN")
    assert str(val) == "zh-CN"
    assert val() == "zh-CN"
    assert val("ja") == "ja"


class _DummyAccount:
    name = "work"
    email_address = "work@example.com"
    imap_host = "imap.example.com"
    imap_port = 993
    enabled = True
    vip_senders: list[str] = ["vip@example.com"]
    vip_domains: list[str] = ["example.com"]
    whitelist_senders: list[str] = []
    whitelist_domains: list[str] = []
    blacklist_senders: list[str] = []
    blacklist_domains: list[str] = []


class _DummyRow:
    importance_level = "P1"
    email_id = 1
    subject = "重要会議の案内"
    sender_name = "Alice"
    sender_email = "alice@example.com"
    category_tags: list[str] = ["work", "meeting"]
    account_name = "work"
    received_at = "2026-10-30T10:00:00"
    phishing_risk = "low"
    reason = "重要案件"


class _DummyEmail:
    subject = "重要会議の案内"
    sender_name = "Alice"
    sender_email = "alice@example.com"
    account_name = "work"
    account_email = "work@example.com"
    received_at = "2026-10-30 10:00:00"
    importance_level = "P1"
    score = 95
    phishing_risk = "low"
    reason = "重要案件"
    action_suggestion = "日程を確認"
    source = "rules"
    model_name = "qwen3.8:27b-q5"
    category_tags: list[str] = ["工作"]
    rule_hits: list[dict[str, Any]] = [
        {"hit_type": "vip_sender", "hit_value": "alice@example.com", "weight": 18, "reason": "发件人命中 VIP 发件人"}
    ]
    phishing_reasons: list[str] = ["Reply-To 域名与发件域名不一致"]
    body_text = "本文です。"
    body_preview = "本文プレビューです。"
    email_id = 1


class _DummyLearnedRule:
    rule_type = "whitelist_sender"
    target = "boss@example.com"
    suggested_weight = 10
    evidence_count = 3
    status = "pending"


def _build_dummy_contexts() -> dict[str, dict[str, Any]]:
    account = _DummyAccount()
    row = _DummyRow()
    email = _DummyEmail()
    learned_rule = _DummyLearnedRule()

    return {
        "base.html": {},
        "index.html": {
            "accounts": [account],
            "rows": [row],
            "filters": {
                "account": "work",
                "importance": "P1",
                "phishing": "low",
                "q": "meeting",
                "from_date": "2026-10-01",
                "to_date": "2026-10-30",
                "unread_only": False,
            },
        },
        "detail.html": {
            "email": email,
        },
        "accounts.html": {
            "accounts": [account],
            "telegram_enabled": True,
            "ollama_base_url": "http://127.0.0.1:11434",
            "ollama_primary_model": "qwen3.8:27b-q5",
        },
        "rules.html": {
            "accounts": [account],
            "base_rules": {"global": {"whitelist_senders": ["boss@example.com"]}},
            "generated_rules": {"global": {}},
        },
        "stats.html": {
            "stats": {
                "days": 7,
                "total_corrections": 5,
                "upward": 2,
                "downward": 2,
                "same_level": 1,
            },
            "learned_rules": [learned_rule],
        },
    }


def test_template_rendering_zh_and_ja() -> None:
    """Render each template with Jinja2 Environment in both zh and ja.

    In ja: none of (历史邮件, 邮箱账户, 学习统计, 发件人, 邮件筛选) should appear.
    In zh: all of them must appear across the rendered templates.
    """
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=True)
    contexts = _build_dummy_contexts()
    forbidden_zh_strings = ["历史邮件", "邮箱账户", "学习统计", "发件人", "邮件筛选"]

    # Test Japanese rendering: none of the forbidden strings may appear
    env.globals["t"] = translator("ja")
    env.globals["ui_lang"] = "ja"
    env.globals["html_lang"] = _HtmlLangValue(html_lang("ja"))
    register_jinja_filters(env, ui_lang="ja", timezone_name="Asia/Tokyo")

    for template_name, ctx in contexts.items():
        template = env.get_template(template_name)
        rendered_ja = template.render(**ctx)
        for forbidden in forbidden_zh_strings:
            assert forbidden not in rendered_ja, (
                f"Forbidden Chinese string '{forbidden}' found in Japanese rendering of {template_name}"
            )
        assert 'lang="ja"' in rendered_ja, f"Missing lang='ja' in rendered {template_name}"

    # Test Chinese rendering: all forbidden strings must appear in their respective templates
    env.globals["t"] = translator("zh")
    env.globals["ui_lang"] = "zh"
    env.globals["html_lang"] = _HtmlLangValue(html_lang("zh"))
    register_jinja_filters(env, ui_lang="zh", timezone_name="Asia/Tokyo")

    all_zh_rendered = ""
    for template_name, ctx in contexts.items():
        template = env.get_template(template_name)
        rendered_zh = template.render(**ctx)
        all_zh_rendered += rendered_zh + "\n"
        assert 'lang="zh-CN"' in rendered_zh, f"Missing lang='zh-CN' in rendered {template_name}"

    for required_zh in forbidden_zh_strings:
        assert required_zh in all_zh_rendered, (
            f"Expected Chinese string '{required_zh}' missing from Chinese rendering"
        )


def test_config_ui_lang(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test UI_LANG resolution in config loader: unset -> zh, JA -> ja, fr -> zh."""
    # 1. Unset -> "zh"
    monkeypatch.delenv("UI_LANG", raising=False)
    env_unset = tmp_path / "unset.env"
    env_unset.write_text("", encoding="utf-8")
    cfg_unset = load_config(env_unset, allow_empty_accounts=True)
    assert cfg_unset.ui_lang == "zh"

    # 2. "JA" -> "ja"
    monkeypatch.delenv("UI_LANG", raising=False)
    env_ja = tmp_path / "ja.env"
    env_ja.write_text("UI_LANG=JA\n", encoding="utf-8")
    cfg_ja = load_config(env_ja, allow_empty_accounts=True)
    assert cfg_ja.ui_lang == "ja"

    # 3. "fr" -> "zh"
    monkeypatch.delenv("UI_LANG", raising=False)
    env_fr = tmp_path / "fr.env"
    env_fr.write_text("UI_LANG=fr\n", encoding="utf-8")
    cfg_fr = load_config(env_fr, allow_empty_accounts=True)
    assert cfg_fr.ui_lang == "zh"


def test_app_config_direct_construction_default_ui_lang() -> None:
    """Verify AppConfig has ui_lang with default 'zh' positioned after non-default fields."""
    all_fields = fields(AppConfig)
    names = [f.name for f in all_fields]
    assert "ui_lang" in names
    ui_lang_field = next(f for f in all_fields if f.name == "ui_lang")
    assert ui_lang_field.default == "zh"


def test_demo_mode_ui_lang(tmp_path: Path) -> None:
    """Verify demo_mode defaults to ui_lang='ja' and respects --lang."""
    env_file = tmp_path / "empty.env"
    env_file.write_text("", encoding="utf-8")
    base_cfg = load_config(env_file, allow_empty_accounts=True)

    demo_cfg = build_demo_config(base_cfg, demo_dir=tmp_path / "demo")
    assert demo_cfg.ui_lang == "ja"

    demo_cfg_zh = build_demo_config(base_cfg, demo_dir=tmp_path / "demo", ui_lang="zh")
    assert demo_cfg_zh.ui_lang == "zh"


def test_reason_templates_translation_and_no_simplified_cjk() -> None:
    """Test every reason template found in rules_engine, phishing_detector, classifier.

    Assert no CJK Simplified-only characters such as 关 键 词 发 件 邮 时 处 计 remain in ja,
    zh returns input unchanged, and unknown text is kept.
    """
    templates = [
        # rules_engine.py
        "发件人命中 VIP 发件人",
        "发件域名命中 VIP 域名",
        "发件人命中白名单",
        "发件域名命中白名单",
        "发件人命中黑名单",
        "发件域名命中黑名单",
        "发件人命中权重规则 hr@",
        "发件域名命中权重规则 github.com",
        "命中关键词 invoice、payment",
        "命中关键词 invoice、payment 等 4 个",
        "命中学习得到的关键词 discount",
        "命中学习得到的关键词 discount（本组共 3 个命中）",
        "邮件中出现明确截止时间或尽快处理提示",
        "邮件带有附件",
        "存在高风险钓鱼特征，需要人工核对",
        "存在中等钓鱼风险信号",
        "邮件信息有限，按保守策略暂列为普通通知",
        "另有high级钓鱼风险信号",
        "另有medium级钓鱼风险信号",
        "另有low级钓鱼风险信号",
        # phishing_detector.py
        "Reply-To 域名与发件域名不一致",
        "发件域名包含疑似伪装字符",
        "链接域名包含疑似伪装字符",
        "邮件中包含直接 IP 链接",
        "正文链接跳转到非发件域名 paypa1-security.test",
        "正文出现账号冻结、验证或付款威胁等措辞",
        "正文使用了明显的紧急催促措辞",
        "存在可疑附件类型 .exe",
        "非可信域名同时出现付款或冻结威胁",
        "显示名或正文提到 PayPal，但发件域名不匹配",
        # classifier.py
        "VIP 发件人 boss@example.com",
        "VIP 域名 example.com",
        "模型未给出明确原因，保留规则解释",
        "因规则命中高优先级信号，按保守策略上调",
        # Semicolon joined combinations
        "命中关键词 invoice、payment；邮件中出现明确截止时间或尽快处理提示",
        "命中关键词 invoice；因规则命中高优先级信号，按保守策略上调；另有high级钓鱼风险信号",
    ]

    simplified_chars = set("关键词发件邮时处计")

    for s in templates:
        ja_text = localize_text(s, "ja")
        # Ja result must have translated the template (must not equal original Chinese string)
        assert ja_text != s, f"String was not translated to Japanese: {s}"
        # Assert no Simplified-only characters remain
        found_simplified = [c for c in ja_text if c in simplified_chars]
        assert not found_simplified, f"Simplified characters {found_simplified} found in ja translation: '{ja_text}' (from '{s}')"

        # zh returns input unchanged
        zh_text = localize_text(s, "zh")
        assert zh_text == s, f"zh did not return input unchanged: expected '{s}', got '{zh_text}'"

    # Unknown text is kept
    unknown_texts = [
        "LLM summary reason for classification",
        "Custom rule reason with no known template",
        "ユーザー独自のメモ",
    ]
    for unk in unknown_texts:
        assert localize_text(unk, "ja") == unk
        assert localize_text(unk, "zh") == unk


def test_tags_and_actions_localization() -> None:
    tags = {
        "工作": "仕事",
        "求职": "就職活動",
        "付款": "支払い",
        "合同": "契約",
        "通知": "通知",
        "日程": "日程",
        "广告": "広告",
        "社交": "SNS",
        "系统": "システム",
        "紧急": "緊急",
        "VIP": "VIP",
    }
    for zh_tag, ja_tag in tags.items():
        assert localize_tag(zh_tag, "ja") == ja_tag
        assert localize_tag(zh_tag, "zh") == zh_tag

    # Unknown tag stays unchanged
    assert localize_tag("custom_tag", "ja") == "custom_tag"
    assert localize_tag("custom_tag", "zh") == "custom_tag"

    actions = {
        "立即处理": "即対応",
        "今天查看": "今日中に確認",
        "可以忽略": "対応不要",
    }
    for zh_act, ja_act in actions.items():
        assert localize_action(zh_act, "ja") == ja_act
        assert localize_action(zh_act, "zh") == zh_act

    assert localize_action("unknown_action", "ja") == "unknown_action"
    assert localize_action("unknown_action", "zh") == "unknown_action"


def test_format_localtime() -> None:
    # ISO string with UTC offset
    assert format_localtime("2026-10-29T05:53:35.042187+00:00", "Asia/Tokyo") == "2026-10-29 14:53"

    # Naive ISO string (treated as UTC)
    assert format_localtime("2026-10-29T05:53:35", "Asia/Tokyo") == "2026-10-29 14:53"

    # Bad input returned unchanged
    assert format_localtime("invalid-date-string", "Asia/Tokyo") == "invalid-date-string"
    assert format_localtime(None, "Asia/Tokyo") == ""
    assert format_localtime("", "Asia/Tokyo") == ""
