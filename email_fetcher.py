from __future__ import annotations

import email
import hashlib
import imaplib
import logging
import re
from datetime import date, datetime, timezone
from email import policy
from email.header import decode_header
from email.message import Message
from email.utils import getaddresses, parsedate_to_datetime, parseaddr

from bs4 import BeautifulSoup

from config import AccountConfig
from models import AttachmentInfo, EmailMessage

LOGGER = logging.getLogger(__name__)

IMAP_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
URL_PATTERN = re.compile(r"https?://[^\s<>\"]+", flags=re.IGNORECASE)
SUBJECT_PREFIX_PATTERN = re.compile(r"^\s*((re|fw|fwd|答复|回复|转发)\s*:\s*)+", flags=re.IGNORECASE)
UID_RESPONSE_PATTERN = re.compile(r"UID\s+(\d+)", flags=re.IGNORECASE)
GB18030_CHARSET_ALIASES = frozenset({"gb2312", "gbk", "x-gbk", "cp936"})
HEADER_FETCH_BATCH_SIZE = 200


def _decode_bytes(payload: bytes, charset: str | None) -> str:
    encoding = (charset or "utf-8").strip().lower() or "utf-8"
    if encoding in GB18030_CHARSET_ALIASES:
        encoding = "gb18030"
    try:
        return payload.decode(encoding, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def decode_header_value(value: str | None) -> str:
    if not value:
        return ""
    parts: list[str] = []
    for fragment, encoding in decode_header(value):
        if isinstance(fragment, bytes):
            parts.append(_decode_bytes(fragment, encoding))
        else:
            parts.append(fragment)
    return "".join(parts).strip()


def normalize_subject(subject: str) -> str:
    normalized = decode_header_value(subject)
    normalized = SUBJECT_PREFIX_PATTERN.sub("", normalized).strip()
    return normalized or "(无主题)"


def _decode_part(part: Message) -> str:
    payload = part.get_payload(decode=True) or b""
    return _decode_bytes(payload, part.get_content_charset())


def _extract_fetch_bytes(payload: object) -> bytes | None:
    if not isinstance(payload, list):
        return None
    for item in payload:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
            return item[1]
    return None


def _extract_text_and_attachments(message: Message) -> tuple[str, bool, list[str], list[AttachmentInfo]]:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    links: list[str] = []
    attachments: list[AttachmentInfo] = []

    for part in message.walk():
        if part.is_multipart():
            continue
        content_type = part.get_content_type()
        filename = decode_header_value(part.get_filename())
        if filename:
            attachments.append(
                AttachmentInfo(
                    filename=filename,
                    content_type=content_type,
                    size=len(part.get_payload(decode=True) or b""),
                )
            )
            continue
        if content_type == "text/plain":
            plain_parts.append(_decode_part(part))
        elif content_type == "text/html":
            html_parts.append(_decode_part(part))

    body = "\n\n".join(item.strip() for item in plain_parts if item.strip())
    has_html = False
    if not body and html_parts:
        has_html = True
        html = "\n".join(html_parts)
        soup = BeautifulSoup(html, "html.parser")
        for anchor in soup.find_all("a", href=True):
            links.append(anchor["href"])
        body = soup.get_text("\n", strip=True)
    else:
        for html in html_parts:
            soup = BeautifulSoup(html, "html.parser")
            for anchor in soup.find_all("a", href=True):
                links.append(anchor["href"])

    links.extend(URL_PATTERN.findall(body))
    unique_links = list(dict.fromkeys(link.strip() for link in links if link.strip()))
    return body.strip(), has_html or bool(html_parts), unique_links, attachments


class EmailFetcher:
    def __init__(self, max_body_chars: int = 4000, imap_timeout_seconds: float = 60.0) -> None:
        self.max_body_chars = max_body_chars
        self.imap_timeout_seconds = imap_timeout_seconds

    def fetch(
        self,
        account: AccountConfig,
        unread_only: bool = True,
        limit: int | None = None,
        since_date: date | None = None,
        skip_message_ids: set[str] | None = None,
    ) -> list[EmailMessage]:
        if not account.enabled:
            return []
        LOGGER.info("连接 IMAP: %s@%s:%s", account.username, account.imap_host, account.imap_port)
        client = self._connect(account)
        try:
            client.select(account.folder, readonly=True)
            criteria = ["UNSEEN" if unread_only else "ALL"]
            if since_date:
                criteria.extend(["SINCE", self._format_imap_date(since_date)])
            LOGGER.info("IMAP 搜索条件: %s | folder=%s", " ".join(criteria), account.folder)
            status, data = client.uid("SEARCH", None, *criteria)
            if status != "OK":
                raise RuntimeError(f"IMAP 搜索失败: {status}")
            raw_search = data[0] if data and data[0] else b""
            uid_list = [item.decode("utf-8", errors="ignore") for item in raw_search.split() if item]
            LOGGER.info("IMAP 搜索命中 %s 封邮件", len(uid_list))
            if skip_message_ids and uid_list:
                uid_list = self._filter_classified_uids(client, uid_list, skip_message_ids)
            if not limit and len(uid_list) >= 200:
                LOGGER.warning(
                    "本次未设置 limit，且命中 %s 封未读邮件；接下来会逐封拉取，耗时会比较长。",
                    len(uid_list),
                )
            if limit:
                uid_list = uid_list[-limit:]
                LOGGER.info("按 limit 裁剪后保留 %s 封", len(uid_list))

            messages: list[EmailMessage] = []
            for index, uid in enumerate(reversed(uid_list), start=1):
                LOGGER.debug("拉取原始邮件 %s/%s uid=%s", index, len(uid_list), uid)
                status, payload = client.uid("FETCH", uid, "(BODY.PEEK[])")
                if status != "OK" or not payload:
                    LOGGER.warning("跳过 uid=%s，fetch 返回异常: %s", uid, status)
                    continue
                raw_bytes = _extract_fetch_bytes(payload)
                if raw_bytes is None:
                    LOGGER.warning("跳过 uid=%s，原始内容不是 bytes", uid)
                    continue
                try:
                    parsed = email.message_from_bytes(raw_bytes, policy=policy.default)
                    parsed_message = self._parse_message(account, uid, parsed)
                    if since_date:
                        effective_time = parsed_message.sent_at or parsed_message.received_at
                        if effective_time.date() < since_date:
                            LOGGER.debug("跳过旧邮件 uid=%s sent_at=%s", uid, effective_time.isoformat())
                            continue
                    messages.append(parsed_message)
                except Exception as exc:  # noqa: BLE001
                    LOGGER.warning("解析邮件失败，账户=%s uid=%s error=%s", account.name, uid, exc)
            return messages
        finally:
            try:
                client.logout()
            except Exception:  # noqa: BLE001
                pass

    def _filter_classified_uids(
        self,
        client: imaplib.IMAP4,
        uid_list: list[str],
        skip_message_ids: set[str],
    ) -> list[str]:
        uid_to_message_id: dict[str, str] = {}
        try:
            for start in range(0, len(uid_list), HEADER_FETCH_BATCH_SIZE):
                batch = uid_list[start : start + HEADER_FETCH_BATCH_SIZE]
                uid_set = ",".join(batch)
                status, payload = client.uid("FETCH", uid_set, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
                if status != "OK" or not isinstance(payload, list):
                    LOGGER.warning("批量拉取 Message-ID 响应异常 (%s)，回退为全量拉取", status)
                    return uid_list
                for idx, item in enumerate(payload):
                    if not isinstance(item, tuple) or len(item) < 2 or not isinstance(item[1], bytes):
                        continue
                    meta_raw, header_bytes = item[0], item[1]
                    meta_text = (
                        meta_raw.decode("utf-8", errors="ignore")
                        if isinstance(meta_raw, bytes)
                        else str(meta_raw)
                    )
                    match = UID_RESPONSE_PATTERN.search(meta_text)
                    if not match and idx + 1 < len(payload):
                        following = payload[idx + 1]
                        if isinstance(following, (bytes, str)):
                            following_text = (
                                following.decode("utf-8", errors="ignore")
                                if isinstance(following, bytes)
                                else following
                            )
                            match = UID_RESPONSE_PATTERN.search(following_text)
                    if not match:
                        continue
                    uid = match.group(1)
                    parsed_header = email.message_from_bytes(header_bytes, policy=policy.default)
                    message_id = (parsed_header.get("Message-ID") or "").strip()
                    if message_id:
                        uid_to_message_id[uid] = message_id
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("批量拉取 Message-ID 失败 (%s)，回退为全量拉取", exc)
            return uid_list

        filtered_uids: list[str] = []
        skipped_count = 0
        for uid in uid_list:
            message_id = uid_to_message_id.get(uid)
            if message_id and message_id in skip_message_ids:
                skipped_count += 1
            else:
                filtered_uids.append(uid)
        LOGGER.info("按 Message-ID 跳过已分类邮件 %s 封，剩余 %s 封待拉取", skipped_count, len(filtered_uids))
        return filtered_uids

    def _connect(self, account: AccountConfig) -> imaplib.IMAP4:
        if account.login_mode not in {"password", "app_password"}:
            raise ValueError(f"暂不支持的登录方式: {account.login_mode}")
        client: imaplib.IMAP4
        if account.use_ssl:
            client = imaplib.IMAP4_SSL(account.imap_host, account.imap_port, timeout=self.imap_timeout_seconds)
        else:
            client = imaplib.IMAP4(account.imap_host, account.imap_port, timeout=self.imap_timeout_seconds)
        client.login(account.username, account.password)
        LOGGER.info("IMAP 登录成功: %s", account.email_address)
        return client

    @staticmethod
    def _format_imap_date(value: date) -> str:
        return f"{value.day:02d}-{IMAP_MONTH_NAMES[value.month - 1]}-{value.year}"

    def _parse_message(self, account: AccountConfig, uid: str, message: Message) -> EmailMessage:
        subject = decode_header_value(message.get("Subject"))
        normalized_subject = normalize_subject(subject)
        sender_name, sender_email = parseaddr(decode_header_value(message.get("From")))
        reply_to = parseaddr(decode_header_value(message.get("Reply-To")))[1]
        to_addresses = [item[1].lower() for item in getaddresses(message.get_all("To", [])) if item[1]]
        cc_addresses = [item[1].lower() for item in getaddresses(message.get_all("Cc", [])) if item[1]]

        sent_at = None
        if message.get("Date"):
            try:
                sent_at = parsedate_to_datetime(message.get("Date"))
                if sent_at.tzinfo is None:
                    sent_at = sent_at.replace(tzinfo=timezone.utc)
            except Exception:  # noqa: BLE001
                sent_at = None

        body_text, has_html, links, attachments = _extract_text_and_attachments(message)
        body_text = re.sub(r"\n{3,}", "\n\n", body_text).strip()
        if len(body_text) > self.max_body_chars:
            body_text = body_text[: self.max_body_chars]

        body_preview = re.sub(r"\s+", " ", body_text).strip()[:280]
        message_id = (message.get("Message-ID") or "").strip()
        sender_email = sender_email.lower()
        sender_domain = sender_email.split("@")[-1] if "@" in sender_email else ""
        references = [item.strip() for item in re.findall(r"<[^>]+>", message.get("References", "") or "")]
        in_reply_to = (message.get("In-Reply-To") or "").strip()
        thread_key = references[-1] if references else in_reply_to or f"{normalized_subject.lower()}::{sender_domain or account.name.lower()}"

        body_hash = hashlib.sha256(
            "\n".join(
                [
                    message_id or "",
                    normalized_subject,
                    sender_email,
                    sent_at.isoformat() if sent_at else "",
                    body_preview,
                ]
            ).encode("utf-8", errors="ignore")
        ).hexdigest()

        if not message_id:
            message_id = f"<generated-{body_hash[:20]}@local>"

        raw_headers = {
            key: decode_header_value(value)
            for key, value in message.items()
            if key in {"From", "To", "Cc", "Reply-To", "Date", "Subject", "Message-ID"}
        }

        return EmailMessage(
            account_name=account.name,
            account_email=account.email_address,
            uid=uid,
            message_id=message_id,
            thread_key=thread_key,
            subject=subject or "(无主题)",
            normalized_subject=normalized_subject,
            sender_name=sender_name or sender_email,
            sender_email=sender_email,
            sender_domain=sender_domain,
            reply_to=reply_to.lower(),
            to_addresses=to_addresses,
            cc_addresses=cc_addresses,
            sent_at=sent_at,
            received_at=sent_at or datetime.now(timezone.utc),
            body_text=body_text,
            body_preview=body_preview,
            body_hash=body_hash,
            has_html=has_html,
            links=links,
            attachments=attachments,
            references=references,
            in_reply_to=in_reply_to,
            unread=True,
            raw_headers=raw_headers,
        )
