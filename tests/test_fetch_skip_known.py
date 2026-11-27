from __future__ import annotations

import base64
import imaplib
from datetime import datetime, timezone
from pathlib import Path

from config import AccountConfig
from email_fetcher import EmailFetcher, decode_header_value
from models import ClassificationResult, EmailMessage
from storage import Storage


def build_account() -> AccountConfig:
    return AccountConfig(
        name="gmail_main",
        email_address="me@example.com",
        username="me@example.com",
        imap_host="imap.example.com",
        imap_port=993,
        password="secret",
    )


def make_raw_email(
    uid: str,
    *,
    message_id: str | None = None,
    subject: str | None = None,
    body: str | None = None,
) -> bytes:
    lines = [
        f"From: sender@example.com",
        f"To: me@example.com",
        f"Subject: {subject or f'Subject {uid}'}",
        "Date: Fri, 02 Jan 2026 09:00:00 +0000",
    ]
    if message_id is not None:
        lines.insert(0, f"Message-ID: {message_id}")
    lines.extend(["", body or f"Body {uid}"])
    return "\r\n".join(lines).encode("utf-8")


class FakeUidImapClient:
    def __init__(
        self,
        raw_messages: dict[str, bytes],
        *,
        header_fetch_status: str = "OK",
        custom_body_payloads: dict[str, list[object]] | None = None,
    ) -> None:
        self.raw_messages = raw_messages
        self.header_fetch_status = header_fetch_status
        self.custom_body_payloads = custom_body_payloads or {}
        self.header_fetch_calls: list[tuple[str, str]] = []
        self.body_fetch_uids: list[str] = []

    def select(self, folder: str, readonly: bool = True) -> tuple[str, list[bytes]]:
        return "OK", [b""]

    def uid(self, command: str, *args: object) -> tuple[str, list[object]]:
        upper = command.upper()
        if upper == "SEARCH":
            joined = " ".join(self.raw_messages.keys()).encode("ascii")
            return "OK", [joined]
        if upper == "FETCH":
            uid_arg, parts = str(args[0]), str(args[1])
            if "HEADER.FIELDS" in parts.upper():
                self.header_fetch_calls.append((uid_arg, parts))
                if self.header_fetch_status != "OK":
                    return self.header_fetch_status, [b"header fetch error"]
                response: list[object] = []
                for index, uid in enumerate(uid_arg.split(","), start=1):
                    raw = self.raw_messages[uid]
                    header_block = raw.split(b"\r\n\r\n", 1)[0]
                    msg_id_lines = [
                        line
                        for line in header_block.split(b"\r\n")
                        if line.lower().startswith(b"message-id:")
                    ]
                    header_bytes = (b"\r\n".join(msg_id_lines) + b"\r\n\r\n") if msg_id_lines else b"\r\n"
                    meta = f"{index} (UID {uid} BODY[HEADER.FIELDS (MESSAGE-ID)] {{{len(header_bytes)}}})".encode(
                        "ascii"
                    )
                    response.append((meta, header_bytes))
                    response.append(b")")
                return "OK", response
            if "BODY.PEEK[]" in parts.upper():
                self.body_fetch_uids.append(uid_arg)
                if uid_arg in self.custom_body_payloads:
                    return "OK", self.custom_body_payloads[uid_arg]
                raw = self.raw_messages[uid_arg]
                meta = f"1 (UID {uid_arg} BODY[] {{{len(raw)}}})".encode("ascii")
                return "OK", [(meta, raw), b")"]
            raise AssertionError(f"Unexpected FETCH parts: {parts}")
        raise AssertionError(f"Unexpected UID command: {command}")

    def logout(self) -> tuple[str, list[bytes]]:
        return "BYE", [b""]


def test_skip_message_ids_fetches_only_new_uid_and_none_fetches_all(monkeypatch) -> None:
    raw_messages = {
        str(uid): make_raw_email(str(uid), message_id=f"<m{uid}@example.com>")
        for uid in range(1, 6)
    }
    skip_ids = {
        "<m1@example.com>",
        "<m2@example.com>",
        "<m4@example.com>",
        "<m5@example.com>",
    }

    client_skip = FakeUidImapClient(raw_messages)
    fetcher = EmailFetcher()
    account = build_account()
    monkeypatch.setattr(fetcher, "_connect", lambda acc: client_skip)

    results_skip = fetcher.fetch(account, skip_message_ids=skip_ids)

    assert len(client_skip.header_fetch_calls) == 1
    assert client_skip.body_fetch_uids == ["3"]
    assert [msg.uid for msg in results_skip] == ["3"]
    assert [msg.message_id for msg in results_skip] == ["<m3@example.com>"]

    client_all = FakeUidImapClient(raw_messages)
    monkeypatch.setattr(fetcher, "_connect", lambda acc: client_all)

    results_all = fetcher.fetch(account, skip_message_ids=None)

    assert client_all.header_fetch_calls == []
    assert client_all.body_fetch_uids == ["5", "4", "3", "2", "1"]
    assert [msg.uid for msg in results_all] == ["5", "4", "3", "2", "1"]


def test_uid_without_message_id_header_is_still_downloaded(monkeypatch) -> None:
    raw_messages = {
        "10": make_raw_email("10", message_id="<known@example.com>"),
        "11": make_raw_email("11", message_id=None),
    }
    client = FakeUidImapClient(raw_messages)
    fetcher = EmailFetcher()
    monkeypatch.setattr(fetcher, "_connect", lambda acc: client)

    results = fetcher.fetch(build_account(), skip_message_ids={"<known@example.com>"})

    assert client.body_fetch_uids == ["11"]
    assert [msg.uid for msg in results] == ["11"]
    assert results[0].message_id.startswith("<generated-")


def test_header_fetch_returning_no_falls_back_to_downloading_all(monkeypatch) -> None:
    raw_messages = {
        "1": make_raw_email("1", message_id="<m1@example.com>"),
        "2": make_raw_email("2", message_id="<m2@example.com>"),
        "3": make_raw_email("3", message_id="<m3@example.com>"),
    }
    client = FakeUidImapClient(raw_messages, header_fetch_status="NO")
    fetcher = EmailFetcher()
    monkeypatch.setattr(fetcher, "_connect", lambda acc: client)

    results = fetcher.fetch(
        build_account(),
        skip_message_ids={"<m1@example.com>", "<m2@example.com>"},
    )

    assert client.body_fetch_uids == ["3", "2", "1"]
    assert [msg.uid for msg in results] == ["3", "2", "1"]


def test_limit_applied_after_skipping_downloads_two_newest_new_messages(monkeypatch) -> None:
    raw_messages = {
        str(uid): make_raw_email(str(uid), message_id=f"<m{uid}@example.com>")
        for uid in range(1, 8)
    }
    # UIDs 2, 4, 6, 7 are known (4 known); UIDs 1, 3, 5 are new (3 new).
    skip_ids = {
        "<m2@example.com>",
        "<m4@example.com>",
        "<m6@example.com>",
        "<m7@example.com>",
    }
    client = FakeUidImapClient(raw_messages)
    fetcher = EmailFetcher()
    monkeypatch.setattr(fetcher, "_connect", lambda acc: client)

    results = fetcher.fetch(build_account(), limit=2, skip_message_ids=skip_ids)

    assert client.body_fetch_uids == ["5", "3"]
    assert [msg.uid for msg in results] == ["5", "3"]


def test_fetch_payload_with_untagged_bytes_before_tuple_is_parsed(monkeypatch) -> None:
    raw_42 = make_raw_email("42", message_id="<m42@example.com>", subject="Untagged Test", body="Hello world")
    client = FakeUidImapClient(
        {"42": raw_42},
        custom_body_payloads={
            "42": [
                b"* 1 FETCH (FLAGS (\\Seen))",
                (b"1 (UID 42 BODY[] {120})", raw_42),
                b")",
            ]
        },
    )
    fetcher = EmailFetcher()
    monkeypatch.setattr(fetcher, "_connect", lambda acc: client)

    results = fetcher.fetch(build_account())

    assert len(results) == 1
    assert results[0].uid == "42"
    assert results[0].subject == "Untagged Test"
    assert results[0].body_text == "Hello world"


def test_decode_header_value_unknown_8bit_falls_back_without_raising() -> None:
    assert decode_header_value("=?unknown-8bit?B?dGVzdA==?=") == "test"


def test_gb2312_labelled_body_and_headers_decode_gb18030_characters(monkeypatch) -> None:
    gb18030_text = "罕见字：䶮 与 𠀀"
    encoded_body = base64.b64encode(gb18030_text.encode("gb18030")).decode("ascii")
    encoded_subj = base64.b64encode("主题：䶮".encode("gb18030")).decode("ascii")
    raw_mime = (
        "Message-ID: <gb18030@example.com>\r\n"
        "From: sender@example.com\r\n"
        f"Subject: =?gb2312?B?{encoded_subj}?=\r\n"
        'Content-Type: text/plain; charset="gb2312"\r\n'
        "Content-Transfer-Encoding: base64\r\n"
        "\r\n"
        f"{encoded_body}\r\n"
    ).encode("ascii")

    client = FakeUidImapClient({"1": raw_mime})
    fetcher = EmailFetcher()
    monkeypatch.setattr(fetcher, "_connect", lambda acc: client)

    results = fetcher.fetch(build_account())

    assert len(results) == 1
    assert results[0].body_text == gb18030_text
    assert decode_header_value(f"=?gb2312?B?{encoded_subj}?=") == "主题：䶮"
    assert decode_header_value(f"=?GBK?B?{encoded_subj}?=") == "主题：䶮"
    assert decode_header_value(f"=?x-gbk?B?{encoded_subj}?=") == "主题：䶮"
    assert decode_header_value(f"=?cp936?B?{encoded_subj}?=") == "主题：䶮"


def test_connect_passes_timeout_to_imap4_ssl(monkeypatch) -> None:
    recorded_calls: list[tuple[str, int, dict[str, object]]] = []

    class RecordingIMAP4SSL:
        def __init__(self, host: str, port: int, **kwargs: object) -> None:
            recorded_calls.append((host, port, kwargs))
            self.login_args: tuple[str, str] | None = None

        def login(self, user: str, password: str) -> tuple[str, list[bytes]]:
            self.login_args = (user, password)
            return "OK", [b"logged in"]

    monkeypatch.setattr(imaplib, "IMAP4_SSL", RecordingIMAP4SSL)

    fetcher = EmailFetcher(imap_timeout_seconds=42.5)
    account = build_account()
    client = fetcher._connect(account)

    assert recorded_calls == [("imap.example.com", 993, {"timeout": 42.5})]
    assert getattr(client, "login_args", None) == ("me@example.com", "secret")


def test_storage_list_classified_message_ids_filters_by_account_and_latest(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "test_mail.db")
    storage.init_db()

    acc1 = build_account()
    acc2 = AccountConfig(
        name="work_mail",
        email_address="work@example.com",
        username="work@example.com",
        imap_host="imap.work.example.com",
        password="secret",
    )
    acc1_id = storage.insert_account_if_missing(acc1)
    acc2_id = storage.insert_account_if_missing(acc2)

    def build_email(account: AccountConfig, uid: str, message_id: str) -> EmailMessage:
        now = datetime(2026, 1, 2, 9, 0, tzinfo=timezone.utc)
        return EmailMessage(
            account_name=account.name,
            account_email=account.email_address,
            uid=uid,
            message_id=message_id,
            thread_key=f"thread-{uid}",
            subject=f"Subject {uid}",
            normalized_subject=f"Subject {uid}",
            sender_name="Sender",
            sender_email="sender@example.com",
            sender_domain="example.com",
            reply_to="sender@example.com",
            to_addresses=[account.email_address],
            cc_addresses=[],
            sent_at=now,
            received_at=now,
            body_text=f"Body {uid}",
            body_preview=f"Body {uid}",
            body_hash=f"hash-{account.name}-{uid}",
        )

    classification = ClassificationResult(
        importance_level="P2",
        score=50,
        reason="normal",
        action_suggestion="今天查看",
        phishing_risk="low",
    )

    email1_id, _ = storage.save_email(acc1_id, build_email(acc1, "1", "<acc1-classified@example.com>"))
    storage.save_classification(email1_id, classification)

    # Unclassified email in account 1
    storage.save_email(acc1_id, build_email(acc1, "2", "<acc1-unclassified@example.com>"))

    # Email in account 1 whose classification is no longer is_latest=1
    email3_id, _ = storage.save_email(acc1_id, build_email(acc1, "3", "<acc1-stale@example.com>"))
    storage.save_classification(email3_id, classification)
    with storage.connect() as conn:
        conn.execute("UPDATE classifications SET is_latest = 0 WHERE email_id = ?", (email3_id,))

    # Classified email in account 2
    email4_id, _ = storage.save_email(acc2_id, build_email(acc2, "4", "<acc2-classified@example.com>"))
    storage.save_classification(email4_id, classification)

    assert storage.list_classified_message_ids(acc1_id) == {"<acc1-classified@example.com>"}
    assert storage.list_classified_message_ids(acc2_id) == {"<acc2-classified@example.com>"}


def test_header_fetch_uid_after_literal_layout_skips_known_messages(monkeypatch) -> None:
    raw_messages = {
        "1": make_raw_email("1", message_id="<m1@example.com>"),
        "2": make_raw_email("2", message_id="<m2@example.com>"),
        "3": make_raw_email("3", message_id="<m3@example.com>"),
    }

    class UidAfterLiteralClient(FakeUidImapClient):
        def uid(self, command: str, *args: object) -> tuple[str, list[object]]:
            upper = command.upper()
            if upper == "FETCH" and len(args) >= 2 and "HEADER.FIELDS" in str(args[1]).upper():
                uid_arg, parts = str(args[0]), str(args[1])
                self.header_fetch_calls.append((uid_arg, parts))
                response: list[object] = []
                for index, uid in enumerate(uid_arg.split(","), start=1):
                    raw = self.raw_messages[uid]
                    header_block = raw.split(b"\r\n\r\n", 1)[0]
                    msg_id_lines = [
                        line
                        for line in header_block.split(b"\r\n")
                        if line.lower().startswith(b"message-id:")
                    ]
                    header_bytes = (b"\r\n".join(msg_id_lines) + b"\r\n\r\n") if msg_id_lines else b"\r\n"
                    meta = f"{index} (BODY[HEADER.FIELDS (MESSAGE-ID)] {{{len(header_bytes)}}}".encode("ascii")
                    response.append((meta, header_bytes))
                    response.append(f" UID {uid})".encode("ascii"))
                return "OK", response
            return super().uid(command, *args)

    client = UidAfterLiteralClient(raw_messages)
    fetcher = EmailFetcher()
    monkeypatch.setattr(fetcher, "_connect", lambda acc: client)

    results = fetcher.fetch(
        build_account(),
        skip_message_ids={"<m1@example.com>", "<m2@example.com>"},
    )

    assert client.body_fetch_uids == ["3"]
    assert len(results) == 1
    assert results[0].uid == "3"
    assert results[0].message_id == "<m3@example.com>"

