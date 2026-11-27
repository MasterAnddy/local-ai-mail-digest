from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone, tzinfo
import re
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SUPPORTED_LANGS = ("zh", "ja")

MESSAGES: dict[str, dict[str, str]] = {
    "zh": {
        # Navigation
        "nav.history": "历史邮件",
        "nav.accounts": "邮箱账户",
        "nav.rules": "白名单 / 黑名单",
        "nav.stats": "学习统计",
        "nav.export_csv": "导出 CSV",
        "nav.export_json": "导出 JSON",
        # Common
        "common.all": "全部",
        "common.yes": "是",
        "common.no": "否",
        "common.none": "无",
        "common.delete": "删除",
        # Index / Filter
        "filter.title": "邮件筛选",
        "filter.account": "邮箱账户",
        "filter.importance": "等级",
        "filter.phishing": "风险",
        "filter.keyword": "关键字",
        "filter.keyword_placeholder": "主题 / 发件人 / 摘要",
        "filter.from_date": "开始日期",
        "filter.to_date": "结束日期",
        "filter.unread_only": "仅未读",
        "filter.submit": "应用筛选",
        # Index / History table
        "history.title": "历史分类结果",
        "history.col_importance": "等级",
        "history.col_email": "邮件",
        "history.col_account": "账户",
        "history.col_time": "时间",
        "history.col_phishing": "风险",
        "history.col_reason": "理由",
        # Detail
        "detail.sender": "发件人：",
        "detail.account": "所属邮箱：",
        "detail.received_at": "接收时间：",
        "detail.importance": "分类结果：",
        "detail.phishing": "欺诈风险：",
        "detail.reason": "理由：",
        "detail.action_suggestion": "动作建议：",
        "detail.source": "来源：",
        "detail.rule_hits": "规则命中",
        "detail.phishing_reasons": "钓鱼触发原因",
        "detail.col_type": "类型",
        "detail.col_value": "命中值",
        "detail.col_weight": "权重",
        "detail.col_reason": "原因",
        "detail.body_preview": "原始邮件摘要",
        "detail.manual_correction": "手动修正",
        "detail.new_importance": "新等级",
        "detail.new_phishing": "新风险",
        "detail.note": "备注",
        "detail.note_placeholder": "可填写你为什么要修正它",
        "detail.save_correction": "保存修正",
        # Accounts
        "accounts.runtime_config": "运行配置",
        "accounts.telegram_status": "Telegram 已配置：",
        "accounts.ollama_url": "Ollama 地址：",
        "accounts.primary_model": "主模型：",
        "accounts.welcome_hint": "如果你刚完成首次安装，现在只需要把邮箱账户加进来，扫描任务就能直接工作。",
        "accounts.form_title": "添加或更新邮箱账户",
        "accounts.name": "账户名称",
        "accounts.name_placeholder": "例如 gmail_main",
        "accounts.email_address": "邮箱地址",
        "accounts.username": "登录用户名",
        "accounts.username_placeholder": "通常与邮箱地址相同",
        "accounts.imap_host": "IMAP 服务器",
        "accounts.imap_port": "端口",
        "accounts.login_mode": "登录方式",
        "accounts.password": "密码 / 应用专用密码",
        "accounts.password_placeholder": "留空表示保留数据库中的旧值",
        "accounts.folder": "文件夹",
        "accounts.enabled": "启用",
        "accounts.ssl": "SSL",
        "accounts.vip_senders": "VIP 发件人",
        "accounts.vip_domains": "VIP 域名",
        "accounts.whitelist_senders": "白名单发件人",
        "accounts.whitelist_domains": "白名单域名",
        "accounts.blacklist_senders": "黑名单发件人",
        "accounts.blacklist_domains": "黑名单域名",
        "accounts.csv_placeholder": "逗号分隔",
        "accounts.save_button": "保存账户",
        "accounts.saved_accounts": "已保存账户",
        "accounts.col_name": "名称",
        "accounts.col_email": "邮箱",
        "accounts.col_imap": "IMAP",
        "accounts.col_status": "状态",
        "accounts.col_rules": "规则",
        "accounts.col_action": "操作",
        "accounts.status_enabled": "启用",
        "accounts.status_disabled": "停用",
        "accounts.badge_whitelist": "白名单",
        "accounts.badge_blacklist": "黑名单",
        # Rules
        "rules.title": "管理白名单 / 黑名单 / VIP",
        "rules.rule_type": "规则类型",
        "rules.type_vip_senders": "VIP 发件人",
        "rules.type_vip_domains": "VIP 域名",
        "rules.type_whitelist_senders": "白名单发件人",
        "rules.type_whitelist_domains": "白名单域名",
        "rules.type_blacklist_senders": "黑名单发件人",
        "rules.type_blacklist_domains": "黑名单域名",
        "rules.scope": "作用域",
        "rules.scope_global": "全局",
        "rules.scope_account": "指定邮箱",
        "rules.account": "邮箱账户",
        "rules.value": "值",
        "rules.value_placeholder": "例如 hr@example.com 或 company.com",
        "rules.submit": "写入规则",
        "rules.base_rules_title": "基础规则 rules.yaml",
        "rules.generated_rules_title": "生成规则 rules.generated.yaml",
        # Stats
        "stats.title": "每周修正统计",
        "stats.window": "统计窗口：",
        "stats.days_unit": "天",
        "stats.total_corrections": "总修正数：",
        "stats.upward": "上调：",
        "stats.downward": "下调：",
        "stats.same_level": "仅改风险：",
        "stats.trigger_learn_title": "触发重新学习规则",
        "stats.auto_apply_label": "自动写入 rules.generated.yaml",
        "stats.auto_apply_no": "否，先生成建议",
        "stats.auto_apply_yes": "是，直接应用",
        "stats.start_learn_button": "开始学习",
        "stats.recent_suggestions_title": "最近学习建议",
        "stats.col_type": "类型",
        "stats.col_target": "目标",
        "stats.col_weight": "建议权重",
        "stats.col_evidence": "证据数",
        "stats.col_status": "状态",
    },
    "ja": {
        # Navigation
        "nav.history": "履歴メール",
        "nav.accounts": "メールアカウント",
        "nav.rules": "ホワイトリスト / ブラックリスト",
        "nav.stats": "学習統計",
        "nav.export_csv": "CSV エクスポート",
        "nav.export_json": "JSON エクスポート",
        # Common
        "common.all": "すべて",
        "common.yes": "はい",
        "common.no": "いいえ",
        "common.none": "なし",
        "common.delete": "削除",
        # Index / Filter
        "filter.title": "メール絞り込み",
        "filter.account": "メールアカウント",
        "filter.importance": "重要度",
        "filter.phishing": "フィッシングリスク",
        "filter.keyword": "キーワード",
        "filter.keyword_placeholder": "件名 / 送信者 / 要約",
        "filter.from_date": "開始日",
        "filter.to_date": "終了日",
        "filter.unread_only": "未読のみ",
        "filter.submit": "絞り込み",
        # Index / History table
        "history.title": "分類履歴",
        "history.col_importance": "重要度",
        "history.col_email": "メール",
        "history.col_account": "アカウント",
        "history.col_time": "受信日時",
        "history.col_phishing": "フィッシングリスク",
        "history.col_reason": "判定理由",
        # Detail
        "detail.sender": "送信者：",
        "detail.account": "対象アカウント：",
        "detail.received_at": "受信日時：",
        "detail.importance": "分類結果：",
        "detail.phishing": "フィッシングリスク：",
        "detail.reason": "判定理由：",
        "detail.action_suggestion": "推奨アクション：",
        "detail.source": "判定元：",
        "detail.rule_hits": "ルール一致",
        "detail.phishing_reasons": "フィッシング判定理由",
        "detail.col_type": "種別",
        "detail.col_value": "一致値",
        "detail.col_weight": "ウェイト",
        "detail.col_reason": "理由",
        "detail.body_preview": "本文プレビュー",
        "detail.manual_correction": "手動修正",
        "detail.new_importance": "修正後の重要度",
        "detail.new_phishing": "修正後のリスク",
        "detail.note": "メモ",
        "detail.note_placeholder": "修正理由を入力できます",
        "detail.save_correction": "修正を保存",
        # Accounts
        "accounts.runtime_config": "動作設定",
        "accounts.telegram_status": "Telegram 設定：",
        "accounts.ollama_url": "Ollama URL：",
        "accounts.primary_model": "メインモデル：",
        "accounts.welcome_hint": "初期設定が完了したら、メールアカウントを追加するだけでスキャンタスクが開始されます。",
        "accounts.form_title": "メールアカウントの追加 / 更新",
        "accounts.name": "アカウント名",
        "accounts.name_placeholder": "例: gmail_main",
        "accounts.email_address": "メールアドレス",
        "accounts.username": "ユーザー名",
        "accounts.username_placeholder": "通常はメールアドレスと同じ",
        "accounts.imap_host": "IMAP サーバー",
        "accounts.imap_port": "ポート",
        "accounts.login_mode": "認証方式",
        "accounts.password": "パスワード / アプリパスワード",
        "accounts.password_placeholder": "空欄の場合は現在の設定を維持",
        "accounts.folder": "フォルダー",
        "accounts.enabled": "有効化",
        "accounts.ssl": "SSL",
        "accounts.vip_senders": "VIP 送信者",
        "accounts.vip_domains": "VIP ドメイン",
        "accounts.whitelist_senders": "ホワイトリスト送信者",
        "accounts.whitelist_domains": "ホワイトリストドメイン",
        "accounts.blacklist_senders": "ブラックリスト送信者",
        "accounts.blacklist_domains": "ブラックリストドメイン",
        "accounts.csv_placeholder": "カンマ区切り",
        "accounts.save_button": "アカウントを保存",
        "accounts.saved_accounts": "登録済みアカウント",
        "accounts.col_name": "名前",
        "accounts.col_email": "メールアドレス",
        "accounts.col_imap": "IMAP",
        "accounts.col_status": "ステータス",
        "accounts.col_rules": "ルール",
        "accounts.col_action": "操作",
        "accounts.status_enabled": "有効",
        "accounts.status_disabled": "無効",
        "accounts.badge_whitelist": "ホワイトリスト",
        "accounts.badge_blacklist": "ブラックリスト",
        # Rules
        "rules.title": "ホワイトリスト / ブラックリスト / VIP 管理",
        "rules.rule_type": "ルール種別",
        "rules.type_vip_senders": "VIP 送信者",
        "rules.type_vip_domains": "VIP ドメイン",
        "rules.type_whitelist_senders": "ホワイトリスト送信者",
        "rules.type_whitelist_domains": "ホワイトリストドメイン",
        "rules.type_blacklist_senders": "ブラックリスト送信者",
        "rules.type_blacklist_domains": "ブラックリストドメイン",
        "rules.scope": "適用範囲",
        "rules.scope_global": "全体",
        "rules.scope_account": "指定アカウント",
        "rules.account": "メールアカウント",
        "rules.value": "設定値",
        "rules.value_placeholder": "例: hr@example.com または company.com",
        "rules.submit": "ルールを追加",
        "rules.base_rules_title": "基本ルール rules.yaml",
        "rules.generated_rules_title": "自動生成ルール rules.generated.yaml",
        # Stats
        "stats.title": "週間修正統計",
        "stats.window": "集計期間：",
        "stats.days_unit": "日",
        "stats.total_corrections": "総修正数：",
        "stats.upward": "上方修正：",
        "stats.downward": "下方修正：",
        "stats.same_level": "リスクのみ変更：",
        "stats.trigger_learn_title": "ルールの再学習を実行",
        "stats.auto_apply_label": "rules.generated.yaml への自動適用",
        "stats.auto_apply_no": "いいえ、まずは提案を生成",
        "stats.auto_apply_yes": "はい、直接適用する",
        "stats.start_learn_button": "学習を開始",
        "stats.recent_suggestions_title": "最近の学習提案",
        "stats.col_type": "種別",
        "stats.col_target": "対象",
        "stats.col_weight": "提案ウェイト",
        "stats.col_evidence": "根拠数",
        "stats.col_status": "ステータス",
    },
}


def html_lang(lang: str | None) -> str:
    normalized = (lang or "").strip().lower()
    if normalized == "ja":
        return "ja"
    return "zh-CN"


class _HtmlLangValue(str):
    """String subclass that also behaves as a callable, ensuring templates can use either {{ html_lang }} or {{ html_lang(ui_lang) }}."""

    def __call__(self, lang: str | None = None) -> str:
        if lang is None:
            return str(self)
        return html_lang(lang)


def translator(lang: str | None) -> Callable[[str], str]:
    normalized = (lang or "").strip().lower()
    if normalized not in SUPPORTED_LANGS:
        normalized = "zh"
    messages = MESSAGES[normalized]
    fallback = MESSAGES["zh"]

    def translate(key: str) -> str:
        if key in messages:
            return messages[key]
        if key in fallback:
            return fallback[key]
        return key

    return translate


TAG_MAP_JA: dict[str, str] = {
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


def localize_tag(tag: Any, lang: str = "zh") -> str:
    if tag is None:
        return ""
    val = str(tag).strip()
    if (lang or "").lower() == "ja":
        return TAG_MAP_JA.get(val, val)
    return val


ACTION_MAP_JA: dict[str, str] = {
    "立即处理": "即対応",
    "今天查看": "今日中に確認",
    "可以忽略": "対応不要",
}


def localize_action(action: Any, lang: str = "zh") -> str:
    if action is None:
        return ""
    val = str(action).strip()
    if (lang or "").lower() == "ja":
        return ACTION_MAP_JA.get(val, val)
    return val


def _translate_inner_matches(inner: str) -> str:
    res = re.sub(r"\s*等\s*(\d+)\s*个", r" など \1 点", inner)
    res = re.sub(r"[（(]本组共\s*(\d+)\s*个命中[）)]", r"（グループ内 \1 点一致）", res)
    return res


_REASON_PATTERNS_JA: list[tuple[re.Pattern[str], Any]] = [
    # Fixed phrases - rules_engine
    (re.compile(r"^发件人命中\s*VIP\s*发件人$"), "送信者が VIP 送信者に一致"),
    (re.compile(r"^发件域名命中\s*VIP\s*域名$"), "送信元ドメインが VIP ドメインに一致"),
    (re.compile(r"^发件人命中白名单$"), "送信者がホワイトリストに一致"),
    (re.compile(r"^发件域名命中白名单$"), "送信元ドメインがホワイトリストに一致"),
    (re.compile(r"^发件人命中黑名单$"), "送信者がブラックリストに一致"),
    (re.compile(r"^发件域名命中黑名单$"), "送信元ドメインがブラックリストに一致"),
    (re.compile(r"^邮件中出现明确截止时间或尽快处理提示$"), "明確な期限または至急対応の表現あり"),
    (re.compile(r"^邮件带有附件$"), "添付ファイルあり"),
    (re.compile(r"^存在高风险钓鱼特征，需要人工核对$"), "高リスクのフィッシング兆候あり。要確認"),
    (re.compile(r"^存在中等钓鱼风险信号$"), "中リスクのフィッシング兆候あり"),
    (re.compile(r"^邮件信息有限，按保守策略暂列为普通通知$"), "メール情報が限られるため、安全策として通常通知に分類"),
    # Fixed phrases - phishing_detector
    (re.compile(r"^Reply-To\s*域名与发件域名不一致$"), "Reply-To のドメインが送信元ドメインと一致しない"),
    (re.compile(r"^发件域名包含疑似伪装字符$"), "送信元ドメインに偽装の疑いがある文字が含まれています"),
    (re.compile(r"^链接域名包含疑似伪装字符$"), "リンク先ドメインに偽装の疑いがある文字が含まれています"),
    (re.compile(r"^邮件中包含直接\s*IP\s*链接$"), "メール内に直接 IP のリンクが含まれています"),
    (re.compile(r"^正文出现账号冻结、验证或付款威胁等措辞$"), "本文にアカウント凍結・認証・支払いの脅威などの表現あり"),
    (re.compile(r"^正文使用了明显的紧急催促措辞$"), "本文に明確な至急・催促の表現あり"),
    (re.compile(r"^非可信域名同时出现付款或冻结威胁$"), "非信頼ドメインかつ支払いまたは凍結の脅威あり"),
    # Fixed phrases - classifier
    (re.compile(r"^因规则命中高优先级信号，按保守策略上调$"), "ルールが高優先度シグナルに一致したため、安全策として引き上げ"),
    (re.compile(r"^模型未给出明确原因，保留规则解释$"), "モデルの判定理由が明確でないため、ルールの説明を保持"),
    # Dynamic templates with variables
    (re.compile(r"^发件人命中权重规则\s*(.+)$"), r"送信者が重みルールに一致：\1"),
    (re.compile(r"^发件域名命中权重规则\s*(.+)$"), r"送信元ドメインが重みルールに一致：\1"),
    (re.compile(r"^正文链接跳转到非发件域名\s*(.+)$"), r"本文リンクの遷移先が送信元ドメインと異なる（\1）"),
    (re.compile(r"^存在可疑附件类型\s*(.+)$"), r"不審な添付ファイル形式あり（\1）"),
    (re.compile(r"^显示名或正文提到\s*(.+?)，但发件域名不匹配$"), r"表示名または本文で \1 に言及しているが、送信元ドメインが不一致"),
    (re.compile(r"^另有\s*(low|medium|high|[a-zA-Z0-9]+)\s*级钓鱼风险信号$"), r"別途 \1 レベルのフィッシングリスク兆候あり"),
    (re.compile(r"^VIP\s*发件人\s*(.+)$"), r"VIP 送信者 \1"),
    (re.compile(r"^VIP\s*域名\s*(.+)$"), r"VIP ドメイン \1"),
    (re.compile(r"^命中学习得到的关键词\s*(.+)$"), lambda m: f"学習済みキーワード一致：{_translate_inner_matches(m.group(1))}"),
    (re.compile(r"^命中关键词\s*(.+)$"), lambda m: f"キーワード一致：{_translate_inner_matches(m.group(1))}"),
]


def _localize_segment(seg: str) -> str:
    cleaned = seg.strip()
    if not cleaned:
        return seg
    for pattern, repl in _REASON_PATTERNS_JA:
        m = pattern.match(cleaned)
        if m:
            if callable(repl):
                return repl(m)
            return pattern.sub(repl, cleaned)
    return seg


def localize_text(text: str, lang: str = "zh") -> str:
    if not text or not isinstance(text, str):
        return text
    if (lang or "").lower() != "ja":
        return text
    if "；" in text:
        return "；".join(_localize_segment(part) for part in text.split("；"))
    if "; " in text:
        return "; ".join(_localize_segment(part) for part in text.split("; "))
    return _localize_segment(text)


def format_localtime(value: Any, tz: str | tzinfo = "Asia/Tokyo") -> str:
    if value is None or value == "":
        return ""
    try:
        if isinstance(value, datetime):
            dt = value
        else:
            raw_str = str(value).strip()
            dt = datetime.fromisoformat(raw_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        target_zone = ZoneInfo(tz) if isinstance(tz, str) else tz
        dt_local = dt.astimezone(target_zone)
        return dt_local.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(value)


def register_jinja_filters(env: Any, ui_lang: str = "zh", timezone_name: str = "Asia/Tokyo") -> None:
    env.filters["loc"] = lambda text, lang=None: localize_text(str(text or ""), lang if lang is not None else ui_lang)
    env.filters["loc_tag"] = lambda tag, lang=None: localize_tag(tag, lang if lang is not None else ui_lang)
    env.filters["loc_action"] = lambda action, lang=None: localize_action(action, lang if lang is not None else ui_lang)
    env.filters["localtime"] = lambda val, tz=None: format_localtime(val, tz if tz is not None else timezone_name)
