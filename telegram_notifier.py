from __future__ import annotations

import html
import logging
import time
from collections import defaultdict
from typing import Any

import requests
from dateutil import parser as date_parser

from config import AppConfig
from storage import Storage

LOGGER = logging.getLogger(__name__)

TELEGRAM_LIMIT = 3800


class TelegramNotifier:
    def __init__(self, config: AppConfig, storage: Storage) -> None:
        self.config = config
        self.storage = storage
        self.session = requests.Session()

    def send_immediate_p1(self, row: dict[str, Any]) -> bool:
        notification_key = f"p1:{row['thread_key'] or row['email_id']}"
        if self.storage.notification_exists(notification_key):
            return False
        message = self._build_p1_message(row)
        return self._send_with_retry(message, notification_key, "p1_immediate", row["email_id"])

    def send_digest(self, rows: list[dict[str, Any]], digest_label: str) -> int:
        collapsed = self._collapse_threads(rows)
        chunks = self._split_chunks(self._build_digest_message(collapsed, digest_label))
        sent = 0
        for index, chunk in enumerate(chunks, start=1):
            notification_key = f"digest:{digest_label}:{index}"
            if self.storage.notification_exists(notification_key):
                continue
            if self._send_with_retry(chunk, notification_key, "digest", None):
                sent += 1
        return sent

    def _send_with_retry(self, text: str, notification_key: str, notification_type: str, email_id: int | None) -> bool:
        if not self.config.telegram.enabled:
            LOGGER.warning("Telegram 未配置，跳过发送: %s", notification_key)
            self.storage.record_notification(notification_type, notification_key, "skipped", email_id=email_id)
            return False

        url = f"https://api.telegram.org/bot{self.config.telegram.bot_token}/sendMessage"
        payload = {
            "chat_id": self.config.telegram.chat_id,
            "text": text,
            "parse_mode": self.config.telegram.parse_mode,
            "disable_web_page_preview": True,
        }

        last_error = ""
        for attempt in range(1, self.config.telegram.retry_count + 1):
            try:
                response = self.session.post(url, data=payload, timeout=15)
                response.raise_for_status()
                data = response.json()
                if not data.get("ok"):
                    raise RuntimeError(str(data))
                message_id = str(data.get("result", {}).get("message_id", ""))
                self.storage.record_notification(
                    notification_type,
                    notification_key,
                    "sent",
                    email_id=email_id,
                    telegram_message_id=message_id,
                    attempts=attempt,
                )
                return True
            except Exception as exc:  # noqa: BLE001
                # requests errors embed the request URL, which contains the bot
                # token; never let it reach logs or notifications.error_message.
                last_error = self._redact(str(exc))
                LOGGER.warning("Telegram 推送失败，第 %s 次重试: %s", attempt, last_error)
                if attempt < self.config.telegram.retry_count:
                    time.sleep(self.config.telegram.retry_backoff_seconds * attempt)

        self.storage.record_notification(
            notification_type,
            notification_key,
            "failed",
            email_id=email_id,
            attempts=self.config.telegram.retry_count,
            error_message=last_error,
        )
        return False

    def _redact(self, text: str) -> str:
        token = self.config.telegram.bot_token
        if token:
            text = text.replace(token, "***")
        return text

    def _build_p1_message(self, row: dict[str, Any]) -> str:
        sender = html.escape(row["sender_name"] or row["sender_email"])
        subject = html.escape(row["subject"] or "(无主题)")
        reason = html.escape(self._shorten(row["reason"], 120))
        received_at = self._format_time(row["received_at"])
        risk = self._format_risk(row["phishing_risk"])
        return (
            "<b>🚨 P1 立即关注</b>\n\n"
            f"<b>{subject}</b>\n"
            f"发件人：{sender}\n"
            f"账户：{html.escape(row['account_name'])}\n"
            f"时间：{received_at}\n\n"
            f"风险：<b>{risk}</b>\n"
            f"建议：<b>{html.escape(row.get('action_suggestion') or '')}</b>\n"
            f"原因：{reason}"
        )

    def _build_digest_message(self, rows: list[dict[str, Any]], digest_label: str) -> str:
        counts = defaultdict(int)
        phishing_high = 0
        job_count = 0
        vip_count = 0
        grouped: dict[str, list[dict[str, Any]]] = {"P1": [], "P2": [], "P3": []}
        job_rows: list[dict[str, Any]] = []
        for row in rows:
            counts[row["importance_level"]] += 1
            if row["phishing_risk"] == "high":
                phishing_high += 1
            if self._is_job_related(row):
                job_count += 1
                job_rows.append(row)
            else:
                grouped[row["importance_level"]].append(row)
            if "VIP" in row["category_tags"]:
                vip_count += 1

        summary = self._build_focus_summary(rows, counts, phishing_high, job_count, vip_count)
        sections = [
            f"<b>📬 每日邮件摘要 {html.escape(digest_label)}</b>",
            "",
            f"<b>今日最值得关注</b>\n{html.escape(summary)}",
            "",
            "<b>统计信息</b>",
            f"• 总数：{len(rows)}",
            f"• P1 / P2 / P3：{counts['P1']} / {counts['P2']} / {counts['P3']}",
            f"• 高风险欺诈：{phishing_high}",
            f"• 求职相关：{job_count}",
            f"• VIP 发件人：{vip_count}",
            "",
        ]

        if job_rows:
            sections.append(f"<b>💼 求职专区（{len(job_rows)}）</b>")
            for index, row in enumerate(job_rows, start=1):
                sections.append(self._build_digest_item(row, index, show_level=True))
                sections.append("")

        for level in ["P1", "P2", "P3"]:
            items = grouped[level]
            if not items:
                continue
            title = {"P1": "⚠️ P1 重要且紧急", "P2": "🟡 P2 重要但不紧急", "P3": "⚪ P3 低优先级"}[level]
            sections.append(f"<b>{title}（{len(items)}）</b>")
            for index, row in enumerate(items, start=1):
                sections.append(self._build_digest_item(row, index))
                sections.append("")
        return "\n".join(sections).strip()

    def _build_focus_summary(
        self,
        rows: list[dict[str, Any]],
        counts: dict[str, int],
        phishing_high: int,
        job_count: int,
        vip_count: int,
    ) -> str:
        if not rows:
            return "当前没有待处理的未读邮件。"
        top = rows[0]
        parts = [f"优先看 {counts['P1']} 封 P1 邮件"]
        if vip_count:
            parts.append(f"其中 {vip_count} 封来自 VIP 发件人")
        if job_count:
            parts.append(f"有 {job_count} 封求职相关邮件")
        if phishing_high:
            parts.append(f"另有 {phishing_high} 封高风险可疑邮件需人工核对")
        parts.append(f"当前最值得先处理的是《{top['subject']}》")
        return "，".join(parts) + "。"

    def _build_digest_item(self, row: dict[str, Any], index: int, show_level: bool = False) -> str:
        sender = html.escape(row["sender_name"] or row["sender_email"])
        subject = html.escape(self._shorten(row["subject"] or "(无主题)", 80))
        reason = html.escape(self._shorten(row["reason"], 90))
        account_name = html.escape(row["account_name"])
        tags = html.escape(self._format_tags(row.get("category_tags", [])))
        action = html.escape(row.get("action_suggestion") or "今天查看")
        risk = self._format_risk(row["phishing_risk"])
        merged_text = f"\n线程合并：另并 {row['merged_count']} 封" if row.get("merged_count", 0) else ""
        lines = [
            f"{index}. <b>{subject}</b>",
            f"发件人：{sender}",
            f"时间：{self._format_time(row['received_at'])}",
            f"邮箱：{account_name}",
        ]
        if show_level:
            lines.append(f"等级：{row['importance_level']}")
        lines.extend(
            [
                f"建议：{action}",
                f"风险：{risk}",
                f"标签：{tags}",
                f"原因：{reason}{merged_text}",
            ]
        )
        return "\n".join(lines)

    @staticmethod
    def _is_job_related(row: dict[str, Any]) -> bool:
        tags = [str(tag).strip().lower() for tag in row.get("category_tags", []) if str(tag).strip()]
        if any(
            keyword in tag
            for tag in tags
            for keyword in ("求职", "求人", "招聘", "面试", "面談", "面接", "採用", "job", "offer", "recruit")
        ):
            return True

        text = " ".join(
            [
                str(row.get("subject") or ""),
                str(row.get("reason") or ""),
                str(row.get("sender_name") or ""),
                str(row.get("sender_email") or ""),
            ]
        ).lower()
        return any(
            keyword in text
            for keyword in (
                "求职",
                "求人",
                "招聘",
                "面试",
                "面談",
                "面接",
                "採用",
                "offer",
                "recruit",
                "interview",
                "job alert",
                "スカウト",
                "応募",
                "転職",
                "履歴書",
                "next step",
                "indeed",
                "doda",
            )
        )

    @staticmethod
    def _format_risk(level: str) -> str:
        return {
            "high": "高",
            "medium": "中",
            "low": "低",
        }.get(str(level).lower(), str(level))

    @staticmethod
    def _format_tags(tags: list[str]) -> str:
        cleaned = [str(tag).strip() for tag in tags if str(tag).strip()]
        return " / ".join(cleaned[:4]) or "通知"

    @staticmethod
    def _shorten(text: str, limit: int) -> str:
        normalized = " ".join(str(text or "").split()).strip()
        if len(normalized) <= limit:
            return normalized
        return normalized[: max(0, limit - 1)].rstrip() + "…"

    def _collapse_threads(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            key = row["thread_key"] or f"{row['normalized_subject']}::{row['account_name']}"
            groups[key].append(row)

        collapsed: list[dict[str, Any]] = []
        for key, items in groups.items():
            ranked = sorted(
                items,
                key=lambda item: (
                    {"P1": 0, "P2": 1, "P3": 2}[item["importance_level"]],
                    -item["score"],
                    item["received_at"],
                ),
            )
            primary = dict(ranked[0])
            primary["merged_count"] = max(0, len(items) - 1)
            primary["thread_key"] = key
            collapsed.append(primary)

        collapsed.sort(
            key=lambda item: (
                {"P1": 0, "P2": 1, "P3": 2}[item["importance_level"]],
                -item["score"],
                item["received_at"],
            )
        )
        return collapsed

    @staticmethod
    def _split_chunks(text: str) -> list[str]:
        if len(text) <= TELEGRAM_LIMIT:
            return [text]
        chunks: list[str] = []
        current = ""
        for block in text.split("\n\n"):
            if len(current) + len(block) + 2 <= TELEGRAM_LIMIT:
                current = f"{current}\n\n{block}".strip()
            else:
                if current:
                    chunks.append(current)
                current = block
        if current:
            chunks.append(current)
        return chunks

    @staticmethod
    def _format_time(raw_value: str) -> str:
        try:
            dt = date_parser.parse(raw_value)
            return dt.strftime("%Y-%m-%d %H:%M")
        except Exception:  # noqa: BLE001
            return raw_value
