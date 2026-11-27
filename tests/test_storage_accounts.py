from __future__ import annotations

from pathlib import Path

from config import AccountConfig
from storage import Storage


def test_storage_persists_account_rule_lists(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "mail.db")
    storage.init_db()
    storage.upsert_account(
        AccountConfig(
            name="gmail_main",
            email_address="me@example.com",
            username="me@example.com",
            imap_host="imap.gmail.com",
            password="secret",
            vip_domains=["company.com"],
            whitelist_senders=["alerts@example.com"],
            blacklist_domains=["promo.example.com"],
        )
    )
    accounts = storage.list_accounts()
    assert len(accounts) == 1
    assert accounts[0].vip_domains == ["company.com"]
    assert accounts[0].whitelist_senders == ["alerts@example.com"]
    assert accounts[0].blacklist_domains == ["promo.example.com"]


def test_storage_can_delete_accounts_by_email(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "mail.db")
    storage.init_db()
    for email_address in ["keep@example.com", "drop@example.com"]:
        storage.upsert_account(
            AccountConfig(
                name=email_address.split("@")[0],
                email_address=email_address,
                username=email_address,
                imap_host="imap.example.com",
                password="secret",
            )
        )

    deleted = storage.delete_accounts_by_email(["drop@example.com"])
    accounts = storage.list_accounts()

    assert deleted == 1
    assert [account.email_address for account in accounts] == ["keep@example.com"]
