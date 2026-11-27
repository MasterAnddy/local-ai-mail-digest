from __future__ import annotations

from datetime import date, datetime, timezone

from config import AccountConfig
from email_fetcher import EmailFetcher
from models import EmailMessage


class FakeImapClient:
    def __init__(self) -> None:
        self.search_args: tuple[object, ...] | None = None
        self.fetch_args: list[tuple[str, str]] = []

    def select(self, folder: str, readonly: bool = True) -> tuple[str, list[bytes]]:
        return "OK", [b""]

    def uid(self, command: str, *args: object) -> tuple[str, list[object]]:
        upper = command.upper()
        if upper == "SEARCH":
            self.search_args = args
            return "OK", [b"1 2"]
        if upper == "FETCH":
            uid_str, parts = str(args[0]), str(args[1])
            self.fetch_args.append((uid_str, parts))
            return "OK", [(f"1 (UID {uid_str} BODY[] {{20}})".encode("ascii"), b"Subject: Test\r\n\r\nBody")]
        raise AssertionError(f"Unexpected UID command: {command}")

    def logout(self) -> tuple[str, list[bytes]]:
        return "BYE", [b""]


def build_account() -> AccountConfig:
    return AccountConfig(
        name="gmail_main",
        email_address="me@example.com",
        username="me@example.com",
        imap_host="imap.example.com",
        password="secret",
    )


def build_message(uid: str, sent_at: datetime) -> EmailMessage:
    return EmailMessage(
        account_name="gmail_main",
        account_email="me@example.com",
        uid=uid,
        message_id=f"<{uid}@example.com>",
        thread_key=f"thread-{uid}",
        subject=f"subject-{uid}",
        normalized_subject=f"subject-{uid}",
        sender_name="Sender",
        sender_email="sender@example.com",
        sender_domain="example.com",
        reply_to="sender@example.com",
        to_addresses=["me@example.com"],
        cc_addresses=[],
        sent_at=sent_at,
        received_at=sent_at,
        body_text="hello",
        body_preview="hello",
        body_hash=f"hash-{uid}",
    )


def test_fetcher_applies_since_date_to_search_and_results(monkeypatch) -> None:
    client = FakeImapClient()
    fetcher = EmailFetcher()
    account = build_account()
    messages_by_uid = {
        "1": build_message("1", datetime(2025, 12, 31, 23, 0, tzinfo=timezone.utc)),
        "2": build_message("2", datetime(2026, 1, 2, 9, 0, tzinfo=timezone.utc)),
    }

    monkeypatch.setattr(fetcher, "_connect", lambda account: client)
    monkeypatch.setattr(fetcher, "_parse_message", lambda account, uid, message: messages_by_uid[uid])

    results = fetcher.fetch(account, unread_only=True, since_date=date(2026, 1, 1))

    assert client.search_args == (None, "UNSEEN", "SINCE", "01-Jan-2026")
    assert [message.uid for message in results] == ["2"]
