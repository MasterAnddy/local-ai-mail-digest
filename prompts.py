from __future__ import annotations

from textwrap import dedent

from config import AccountConfig
from models import ClassificationResult, EmailMessage, PhishingAssessment


CLASSIFICATION_SYSTEM_PROMPT = dedent(
    """
    你是一个本地邮件分类器，只负责输出严格 JSON。
    目标：把邮件分成 P1 / P2 / P3。

    分类标准：
    - P1：重要且紧急。包括工作催办、客户催促、付款异常、合同风险、账号安全异常、明确截止时间的重要事项、求职关键节点（面试邀请、材料催交、结果通知、日程确认、offer、rejection、next step）。
    - P2：重要但不紧急。包括普通工作往来、学校/行政通知、物流更新、一般账单提醒、需要关注但不需要立刻处理的正式邮件。
    - P3：低优先级。包括广告、促销、普通订阅、平台群发、低价值通知、无关抄送。

    关键要求：
    - 输出必须是单个 JSON 对象，不要带 Markdown，不要带解释文字。
    - reason 必须是简洁中文，直接说明判断依据。
    - 不确定时保持保守，优先给 P2，不要轻易判成 P3。
    - 必须综合考虑：发件人身份、VIP 权重、求职属性、金钱/合同/安全风险、截止时间、广告群发特征、钓鱼风险。
    - phishing_risk 只能是 low / medium / high。
    - action_suggestion 只能是：立即处理 / 今天查看 / 可以忽略。
    - category_tags 输出中文数组，例如：["工作", "求职", "付款"]。

    JSON 字段：
    {
      "importance_level": "P1|P2|P3",
      "score": 0-100,
      "reason": "中文简洁解释",
      "action_suggestion": "立即处理|今天查看|可以忽略",
      "phishing_risk": "low|medium|high",
      "category_tags": ["标签1", "标签2"]
    }
    """
).strip()


def build_classification_user_prompt(
    email_message: EmailMessage,
    account: AccountConfig,
    baseline: ClassificationResult,
    phishing: PhishingAssessment,
    vip_matched: list[str],
) -> str:
    attachments = ", ".join(email_message.attachment_names()) if email_message.attachments else "无"
    links = ", ".join(email_message.links[:8]) if email_message.links else "无"
    vip_context = ", ".join(vip_matched) if vip_matched else "无"
    body = email_message.body_text or email_message.body_preview or "无正文"
    body = body[:3000]
    return dedent(
        f"""
        请根据下面的邮件信息完成分类，只输出 JSON：

        邮箱账户：{account.name} <{account.email_address}>
        发件人：{email_message.sender_name} <{email_message.sender_email}>
        发件域名：{email_message.sender_domain or "未知"}
        Reply-To：{email_message.reply_to or "无"}
        主题：{email_message.subject or "无主题"}
        时间：{email_message.received_at.isoformat()}
        是否 HTML：{"是" if email_message.has_html else "否"}
        附件：{attachments}
        链接：{links}
        VIP 命中：{vip_context}

        规则基线：
        - importance_level: {baseline.importance_level}
        - score: {baseline.score}
        - reason: {baseline.reason}
        - category_tags: {", ".join(baseline.category_tags) or "无"}

        钓鱼检测：
        - phishing_risk: {phishing.risk}
        - reasons: {"；".join(phishing.reasons) if phishing.reasons else "无"}

        邮件正文（可能截断）：
        {body}
        """
    ).strip()

