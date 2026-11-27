from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from config import AccountConfig
from models import ClassificationResult, EmailMessage

VALID_IMPORTANCE_LEVELS = frozenset({"P1", "P2", "P3"})
VALID_PHISHING_RISKS = frozenset({"low", "medium", "high"})


class Storage:
    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database_path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    @contextmanager
    def _connection_scope(self, conn: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
        """Reuse the caller's connection (and transaction) or open a new one."""
        if conn is not None:
            yield conn
            return
        with self.connect() as own_conn:
            yield own_conn

    def init_db(self) -> None:
        with self.connect() as conn:
            # WAL is persistent per database file; lets the web panel read while
            # a scan writes.
            conn.execute("PRAGMA journal_mode = WAL").fetchone()
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email_address TEXT NOT NULL UNIQUE,
                    username TEXT NOT NULL,
                    imap_host TEXT NOT NULL,
                    imap_port INTEGER NOT NULL,
                    login_mode TEXT NOT NULL,
                    password TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    folder TEXT NOT NULL DEFAULT 'INBOX',
                    use_ssl INTEGER NOT NULL DEFAULT 1,
                    vip_senders_json TEXT NOT NULL DEFAULT '[]',
                    vip_domains_json TEXT NOT NULL DEFAULT '[]',
                    whitelist_senders_json TEXT NOT NULL DEFAULT '[]',
                    whitelist_domains_json TEXT NOT NULL DEFAULT '[]',
                    blacklist_senders_json TEXT NOT NULL DEFAULT '[]',
                    blacklist_domains_json TEXT NOT NULL DEFAULT '[]',
                    last_seen_at TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS emails (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id INTEGER NOT NULL,
                    uid TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    message_hash TEXT NOT NULL,
                    thread_key TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    normalized_subject TEXT NOT NULL,
                    sender_name TEXT,
                    sender_email TEXT NOT NULL,
                    sender_domain TEXT,
                    reply_to TEXT,
                    sent_at TEXT,
                    received_at TEXT NOT NULL,
                    body_preview TEXT,
                    body_text TEXT,
                    has_html INTEGER NOT NULL DEFAULT 0,
                    unread INTEGER NOT NULL DEFAULT 1,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(account_id) REFERENCES accounts(id)
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_emails_account_message_id
                ON emails(account_id, message_id);

                CREATE UNIQUE INDEX IF NOT EXISTS idx_emails_account_hash
                ON emails(account_id, message_hash);

                CREATE INDEX IF NOT EXISTS idx_emails_thread_key
                ON emails(thread_key);

                CREATE TABLE IF NOT EXISTS classifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email_id INTEGER NOT NULL,
                    importance_level TEXT NOT NULL,
                    score INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    action_suggestion TEXT NOT NULL,
                    phishing_risk TEXT NOT NULL,
                    category_tags_json TEXT NOT NULL,
                    phishing_reasons_json TEXT NOT NULL,
                    rule_hits_json TEXT NOT NULL,
                    source TEXT NOT NULL,
                    model_name TEXT,
                    raw_model_output_json TEXT,
                    confidence REAL,
                    is_latest INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(email_id) REFERENCES emails(id)
                );

                CREATE INDEX IF NOT EXISTS idx_classifications_email_latest
                ON classifications(email_id, is_latest);

                CREATE TABLE IF NOT EXISTS notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email_id INTEGER,
                    notification_type TEXT NOT NULL,
                    notification_key TEXT NOT NULL UNIQUE,
                    telegram_message_id TEXT,
                    status TEXT NOT NULL,
                    error_message TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(email_id) REFERENCES emails(id)
                );

                CREATE TABLE IF NOT EXISTS user_corrections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email_id INTEGER NOT NULL,
                    original_importance_level TEXT NOT NULL,
                    corrected_importance_level TEXT NOT NULL,
                    original_phishing_risk TEXT NOT NULL,
                    corrected_phishing_risk TEXT NOT NULL,
                    note TEXT,
                    corrected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(email_id) REFERENCES emails(id)
                );

                CREATE TABLE IF NOT EXISTS learned_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rule_type TEXT NOT NULL,
                    target TEXT NOT NULL,
                    suggested_weight REAL,
                    evidence_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    source_window_start TEXT NOT NULL,
                    source_window_end TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    applied_at TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS rule_hits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email_id INTEGER NOT NULL,
                    classification_id INTEGER NOT NULL,
                    hit_type TEXT NOT NULL,
                    hit_value TEXT NOT NULL,
                    weight REAL NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(email_id) REFERENCES emails(id),
                    FOREIGN KEY(classification_id) REFERENCES classifications(id)
                );

                -- Serves the correlated subqueries in list_email_rows /
                -- get_email_detail / list_correction_labels
                -- (WHERE email_id = ? ORDER BY corrected_at [, id], MAX(corrected_at)).
                CREATE INDEX IF NOT EXISTS idx_user_corrections_email_corrected
                ON user_corrections(email_id, corrected_at);

                CREATE INDEX IF NOT EXISTS idx_emails_received_at
                ON emails(received_at);
                """
            )
            self._ensure_account_columns(conn)

    def _ensure_account_columns(self, conn: sqlite3.Connection) -> None:
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(accounts)").fetchall()}
        required_columns = {
            "password": "TEXT",
            "folder": "TEXT NOT NULL DEFAULT 'INBOX'",
            "use_ssl": "INTEGER NOT NULL DEFAULT 1",
            "vip_senders_json": "TEXT NOT NULL DEFAULT '[]'",
            "vip_domains_json": "TEXT NOT NULL DEFAULT '[]'",
            "whitelist_senders_json": "TEXT NOT NULL DEFAULT '[]'",
            "whitelist_domains_json": "TEXT NOT NULL DEFAULT '[]'",
            "blacklist_senders_json": "TEXT NOT NULL DEFAULT '[]'",
            "blacklist_domains_json": "TEXT NOT NULL DEFAULT '[]'",
        }
        for column_name, ddl in required_columns.items():
            if column_name not in existing:
                conn.execute(f"ALTER TABLE accounts ADD COLUMN {column_name} {ddl}")

    def upsert_account(self, account: AccountConfig) -> int:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO accounts (
                    name, email_address, username, imap_host, imap_port, login_mode, password,
                    enabled, folder, use_ssl, vip_senders_json, vip_domains_json,
                    whitelist_senders_json, whitelist_domains_json, blacklist_senders_json,
                    blacklist_domains_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(email_address) DO UPDATE SET
                    name = excluded.name,
                    username = excluded.username,
                    imap_host = excluded.imap_host,
                    imap_port = excluded.imap_port,
                    login_mode = excluded.login_mode,
                    password = CASE
                        WHEN excluded.password IS NULL OR excluded.password = '' THEN accounts.password
                        ELSE excluded.password
                    END,
                    enabled = excluded.enabled,
                    folder = excluded.folder,
                    use_ssl = excluded.use_ssl,
                    vip_senders_json = excluded.vip_senders_json,
                    vip_domains_json = excluded.vip_domains_json,
                    whitelist_senders_json = excluded.whitelist_senders_json,
                    whitelist_domains_json = excluded.whitelist_domains_json,
                    blacklist_senders_json = excluded.blacklist_senders_json,
                    blacklist_domains_json = excluded.blacklist_domains_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    account.name,
                    account.email_address,
                    account.username,
                    account.imap_host,
                    account.imap_port,
                    account.login_mode,
                    account.password,
                    1 if account.enabled else 0,
                    account.folder,
                    1 if account.use_ssl else 0,
                    json.dumps(account.vip_senders, ensure_ascii=False),
                    json.dumps(account.vip_domains, ensure_ascii=False),
                    json.dumps(account.whitelist_senders, ensure_ascii=False),
                    json.dumps(account.whitelist_domains, ensure_ascii=False),
                    json.dumps(account.blacklist_senders, ensure_ascii=False),
                    json.dumps(account.blacklist_domains, ensure_ascii=False),
                ),
            )
            row = conn.execute("SELECT id FROM accounts WHERE email_address = ?", (account.email_address,)).fetchone()
            if not row:
                raise RuntimeError(f"账户写入失败: {account.email_address}")
            return int(row["id"])

    def insert_account_if_missing(self, account: AccountConfig) -> int:
        """Insert the account only when no row with this email address exists.

        Existing rows (enabled flag, VIP / white / black lists, IMAP settings
        edited in the web panel) are never overwritten. Returns the account id
        either way.
        """
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id FROM accounts WHERE lower(email_address) = lower(?) ORDER BY id LIMIT 1",
                (account.email_address,),
            ).fetchone()
            if row:
                return int(row["id"])
            conn.execute(
                """
                INSERT INTO accounts (
                    name, email_address, username, imap_host, imap_port, login_mode, password,
                    enabled, folder, use_ssl, vip_senders_json, vip_domains_json,
                    whitelist_senders_json, whitelist_domains_json, blacklist_senders_json,
                    blacklist_domains_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(email_address) DO NOTHING
                """,
                (
                    account.name,
                    account.email_address,
                    account.username,
                    account.imap_host,
                    account.imap_port,
                    account.login_mode,
                    account.password,
                    1 if account.enabled else 0,
                    account.folder,
                    1 if account.use_ssl else 0,
                    json.dumps(account.vip_senders, ensure_ascii=False),
                    json.dumps(account.vip_domains, ensure_ascii=False),
                    json.dumps(account.whitelist_senders, ensure_ascii=False),
                    json.dumps(account.whitelist_domains, ensure_ascii=False),
                    json.dumps(account.blacklist_senders, ensure_ascii=False),
                    json.dumps(account.blacklist_domains, ensure_ascii=False),
                ),
            )
            row = conn.execute("SELECT id FROM accounts WHERE email_address = ?", (account.email_address,)).fetchone()
            if not row:
                raise RuntimeError(f"账户写入失败: {account.email_address}")
            return int(row["id"])

    def list_accounts(self, include_disabled: bool = True) -> list[AccountConfig]:
        with self.connect() as conn:
            if include_disabled:
                rows = conn.execute("SELECT * FROM accounts ORDER BY enabled DESC, name ASC").fetchall()
            else:
                rows = conn.execute("SELECT * FROM accounts WHERE enabled = 1 ORDER BY name ASC").fetchall()
        return [self._row_to_account(row) for row in rows]

    def delete_account(self, account_id: int) -> None:
        with self.connect() as conn:
            self._delete_accounts_with_dependents(conn, [int(account_id)])

    def delete_accounts_by_email(self, email_addresses: list[str]) -> int:
        normalized = [item.strip().lower() for item in email_addresses if item and item.strip()]
        if not normalized:
            return 0
        placeholders = ",".join("?" for _ in normalized)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT id FROM accounts WHERE lower(email_address) IN ({placeholders})",
                normalized,
            ).fetchall()
            return self._delete_accounts_with_dependents(conn, [int(row["id"]) for row in rows])

    @staticmethod
    def _delete_accounts_with_dependents(conn: sqlite3.Connection, account_ids: list[int]) -> int:
        """Delete accounts and every row that references them, on one connection.

        Child tables reference accounts/emails/classifications without
        ON DELETE CASCADE while foreign_keys = ON, so dependents are removed
        first. Everything runs in the caller's transaction (committed by
        connect()), so a failure leaves the database untouched.
        Returns the number of deleted accounts.
        """
        if not account_ids:
            return 0
        placeholders = ",".join("?" for _ in account_ids)
        email_ids_sql = f"SELECT id FROM emails WHERE account_id IN ({placeholders})"
        params = list(account_ids)
        conn.execute(
            f"""
            DELETE FROM rule_hits
            WHERE email_id IN ({email_ids_sql})
               OR classification_id IN (SELECT id FROM classifications WHERE email_id IN ({email_ids_sql}))
            """,
            params + params,
        )
        conn.execute(f"DELETE FROM user_corrections WHERE email_id IN ({email_ids_sql})", params)
        conn.execute(f"DELETE FROM notifications WHERE email_id IN ({email_ids_sql})", params)
        conn.execute(f"DELETE FROM classifications WHERE email_id IN ({email_ids_sql})", params)
        conn.execute(f"DELETE FROM emails WHERE account_id IN ({placeholders})", params)
        cursor = conn.execute(f"DELETE FROM accounts WHERE id IN ({placeholders})", params)
        return int(cursor.rowcount or 0)

    def mark_account_seen(self, account_id: int) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE accounts SET last_seen_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (account_id,),
            )

    def save_email(self, account_id: int, email_message: EmailMessage) -> tuple[int, bool]:
        metadata_json = json.dumps(email_message.to_metadata(), ensure_ascii=False)
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT id FROM emails
                WHERE account_id = ? AND (message_id = ? OR message_hash = ?)
                """,
                (account_id, email_message.message_id, email_message.body_hash),
            ).fetchone()
            if row:
                email_id = int(row["id"])
                conn.execute(
                    """
                    UPDATE emails
                    SET uid = ?, thread_key = ?, subject = ?, normalized_subject = ?, sender_name = ?,
                        sender_email = ?, sender_domain = ?, reply_to = ?, sent_at = ?, received_at = ?,
                        body_preview = ?, body_text = ?, has_html = ?, unread = ?, metadata_json = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (
                        email_message.uid,
                        email_message.thread_key,
                        email_message.subject,
                        email_message.normalized_subject,
                        email_message.sender_name,
                        email_message.sender_email,
                        email_message.sender_domain,
                        email_message.reply_to,
                        email_message.sent_at.isoformat() if email_message.sent_at else None,
                        email_message.received_at.isoformat(),
                        email_message.body_preview,
                        email_message.body_text,
                        1 if email_message.has_html else 0,
                        1 if email_message.unread else 0,
                        metadata_json,
                        email_id,
                    ),
                )
                return email_id, False

            cursor = conn.execute(
                """
                INSERT INTO emails (
                    account_id, uid, message_id, message_hash, thread_key, subject, normalized_subject,
                    sender_name, sender_email, sender_domain, reply_to, sent_at, received_at, body_preview,
                    body_text, has_html, unread, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    account_id,
                    email_message.uid,
                    email_message.message_id,
                    email_message.body_hash,
                    email_message.thread_key,
                    email_message.subject,
                    email_message.normalized_subject,
                    email_message.sender_name,
                    email_message.sender_email,
                    email_message.sender_domain,
                    email_message.reply_to,
                    email_message.sent_at.isoformat() if email_message.sent_at else None,
                    email_message.received_at.isoformat(),
                    email_message.body_preview,
                    email_message.body_text,
                    1 if email_message.has_html else 0,
                    1 if email_message.unread else 0,
                    metadata_json,
                ),
            )
            return int(cursor.lastrowid), True

    def get_latest_classification(self, email_id: int) -> sqlite3.Row | None:
        with self.connect() as conn:
            return conn.execute(
                """
                SELECT * FROM classifications
                WHERE email_id = ? AND is_latest = 1
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (email_id,),
            ).fetchone()

    def list_classified_message_ids(self, account_id: int) -> set[str]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT e.message_id
                FROM emails e
                JOIN classifications c ON c.email_id = e.id AND c.is_latest = 1
                WHERE e.account_id = ?
                """,
                (account_id,),
            ).fetchall()
        return {str(row["message_id"]).strip() for row in rows if row["message_id"] and str(row["message_id"]).strip()}

    def save_classification(self, email_id: int, result: ClassificationResult, conn: sqlite3.Connection | None = None) -> int:
        with self._connection_scope(conn) as conn:
            conn.execute("UPDATE classifications SET is_latest = 0 WHERE email_id = ?", (email_id,))
            cursor = conn.execute(
                """
                INSERT INTO classifications (
                    email_id, importance_level, score, reason, action_suggestion, phishing_risk,
                    category_tags_json, phishing_reasons_json, rule_hits_json, source, model_name,
                    raw_model_output_json, confidence, is_latest, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    email_id,
                    result.importance_level,
                    result.score,
                    result.reason,
                    result.action_suggestion,
                    result.phishing_risk,
                    json.dumps(result.category_tags, ensure_ascii=False),
                    json.dumps(result.phishing_reasons, ensure_ascii=False),
                    json.dumps([hit.to_dict() for hit in result.rule_hits], ensure_ascii=False),
                    result.source,
                    result.model_name,
                    json.dumps(result.raw_model_output, ensure_ascii=False) if result.raw_model_output else None,
                    result.confidence,
                    result.created_at.isoformat(),
                ),
            )
            classification_id = int(cursor.lastrowid)
            for hit in result.rule_hits:
                conn.execute(
                    """
                    INSERT INTO rule_hits (email_id, classification_id, hit_type, hit_value, weight, details_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        email_id,
                        classification_id,
                        hit.hit_type,
                        hit.hit_value,
                        hit.weight,
                        json.dumps(hit.to_dict(), ensure_ascii=False),
                    ),
                )
            return classification_id

    def notification_exists(self, notification_key: str) -> bool:
        """True only when the notification was actually sent.

        Rows recorded as `failed` or `skipped` must not block a later retry;
        record_notification upserts on notification_key, so a later success
        overwrites them.
        """
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM notifications WHERE notification_key = ? AND status = 'sent' LIMIT 1",
                (notification_key,),
            ).fetchone()
            return row is not None

    def record_notification(
        self,
        notification_type: str,
        notification_key: str,
        status: str,
        email_id: int | None = None,
        telegram_message_id: str | None = None,
        attempts: int = 0,
        error_message: str | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO notifications (
                    email_id, notification_type, notification_key, telegram_message_id,
                    status, error_message, attempts, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(notification_key) DO UPDATE SET
                    telegram_message_id = excluded.telegram_message_id,
                    status = excluded.status,
                    error_message = excluded.error_message,
                    attempts = excluded.attempts,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (email_id, notification_type, notification_key, telegram_message_id, status, error_message, attempts),
            )

    def list_email_rows(
        self,
        account_name: str | None = None,
        importance_level: str | None = None,
        phishing_risk: str | None = None,
        search: str | None = None,
        unread_only: bool = False,
        from_date: str | None = None,
        to_date: str | None = None,
        limit: int = 200,
        tz: tzinfo | str | None = None,
    ) -> list[dict[str, Any]]:
        conditions = ["c.is_latest = 1"]
        params: list[Any] = []
        if account_name:
            conditions.append("a.name = ?")
            params.append(account_name)
        if importance_level:
            conditions.append("c.importance_level = ?")
            params.append(importance_level)
        if phishing_risk:
            conditions.append("c.phishing_risk = ?")
            params.append(phishing_risk)
        if unread_only:
            conditions.append("e.unread = 1")
        if search:
            conditions.append("(e.subject LIKE ? OR e.sender_email LIKE ? OR e.body_preview LIKE ?)")
            wildcard = f"%{search}%"
            params.extend([wildcard, wildcard, wildcard])
        # SQLite's date()/datetime() normalise offset timestamps to UTC. With a
        # timezone, compare against the UTC instants of local midnight so that
        # mail received 00:00-08:59 in Asia/Tokyo lands in the right local day.
        zone = self._resolve_timezone(tz) if tz is not None else None
        if from_date:
            if zone is not None:
                conditions.append("datetime(e.received_at) >= datetime(?)")
                params.append(self._local_day_start_utc(from_date, zone))
            else:
                conditions.append("date(e.received_at) >= date(?)")
                params.append(from_date)
        if to_date:
            if zone is not None:
                conditions.append("datetime(e.received_at) < datetime(?)")
                params.append(self._local_day_start_utc(to_date, zone, offset_days=1))
            else:
                conditions.append("date(e.received_at) <= date(?)")
                params.append(to_date)

        query = f"""
            SELECT
                e.*,
                a.name AS account_name,
                a.email_address AS account_email,
                c.id AS classification_id,
                c.importance_level,
                c.score,
                c.reason,
                c.action_suggestion,
                c.phishing_risk,
                c.category_tags_json,
                c.phishing_reasons_json,
                c.rule_hits_json,
                c.source,
                c.model_name,
                c.confidence,
                (
                    SELECT corrected_importance_level
                    FROM user_corrections uc
                    WHERE uc.email_id = e.id
                    ORDER BY uc.corrected_at DESC
                    LIMIT 1
                ) AS latest_corrected_importance_level
            FROM emails e
            JOIN accounts a ON a.id = e.account_id
            JOIN classifications c ON c.email_id = e.id
            WHERE {" AND ".join(conditions)}
            ORDER BY
                CASE c.importance_level WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 ELSE 3 END,
                e.received_at DESC
            LIMIT ?
        """
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._row_to_email_dict(row) for row in rows]

    def get_email_detail(self, email_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    e.*,
                    a.name AS account_name,
                    a.email_address AS account_email,
                    c.id AS classification_id,
                    c.importance_level,
                    c.score,
                    c.reason,
                    c.action_suggestion,
                    c.phishing_risk,
                    c.category_tags_json,
                    c.phishing_reasons_json,
                    c.rule_hits_json,
                    c.source,
                    c.model_name,
                    c.confidence,
                    (
                        SELECT corrected_importance_level
                        FROM user_corrections uc
                        WHERE uc.email_id = e.id
                        ORDER BY uc.corrected_at DESC
                        LIMIT 1
                    ) AS latest_corrected_importance_level
                FROM emails e
                JOIN accounts a ON a.id = e.account_id
                JOIN classifications c ON c.email_id = e.id AND c.is_latest = 1
                WHERE e.id = ?
                """,
                (email_id,),
            ).fetchone()
        return self._row_to_email_dict(row) if row else None

    def apply_manual_correction(self, email_id: int, corrected_importance_level: str, corrected_phishing_risk: str, note: str = "") -> None:
        if corrected_importance_level not in VALID_IMPORTANCE_LEVELS:
            raise ValueError(f"无效的重要等级: {corrected_importance_level}，只允许 P1 / P2 / P3。")
        if corrected_phishing_risk not in VALID_PHISHING_RISKS:
            raise ValueError(f"无效的钓鱼风险: {corrected_phishing_risk}，只允许 low / medium / high。")
        note = note or ""
        # One connection = one transaction: the correction row and the new
        # manual classification are committed together or not at all.
        with self.connect() as conn:
            current = conn.execute(
                """
                SELECT * FROM classifications
                WHERE email_id = ? AND is_latest = 1
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (email_id,),
            ).fetchone()
            if not current:
                raise ValueError("该邮件还没有分类结果。")
            conn.execute(
                """
                INSERT INTO user_corrections (
                    email_id, original_importance_level, corrected_importance_level,
                    original_phishing_risk, corrected_phishing_risk, note
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    email_id,
                    current["importance_level"],
                    corrected_importance_level,
                    current["phishing_risk"],
                    corrected_phishing_risk,
                    note,
                ),
            )

            updated = ClassificationResult(
                importance_level=corrected_importance_level,
                score=int(current["score"]),
                reason=note.strip() or current["reason"],
                action_suggestion={"P1": "立即处理", "P2": "今天查看", "P3": "可以忽略"}[corrected_importance_level],
                phishing_risk=corrected_phishing_risk,
                category_tags=json.loads(current["category_tags_json"]),
                phishing_reasons=json.loads(current["phishing_reasons_json"]),
                rule_hits=[],
                source="manual",
                model_name=current["model_name"],
                raw_model_output=json.loads(current["raw_model_output_json"]) if current["raw_model_output_json"] else None,
                confidence=1.0,
            )
            self.save_classification(email_id, updated, conn=conn)

    def list_corrections_for_learning(self, days: int = 7) -> list[dict[str, Any]]:
        window_start = datetime.now(timezone.utc) - timedelta(days=days)
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    uc.*,
                    e.subject,
                    e.normalized_subject,
                    e.body_preview,
                    e.sender_email,
                    e.sender_domain,
                    a.name AS account_name
                FROM user_corrections uc
                JOIN emails e ON e.id = uc.email_id
                JOIN accounts a ON a.id = e.account_id
                WHERE datetime(uc.corrected_at) >= datetime(?)
                ORDER BY uc.corrected_at DESC
                """,
                (window_start.isoformat(),),
            ).fetchall()
        return [dict(row) for row in rows]

    def replace_learned_rules(self, suggestions: list[dict[str, Any]], window_start: datetime, window_end: datetime, status: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM learned_rules WHERE status = 'pending'")
            for suggestion in suggestions:
                conn.execute(
                    """
                    INSERT INTO learned_rules (
                        rule_type, target, suggested_weight, evidence_count, status,
                        source_window_start, source_window_end, details_json, applied_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        suggestion["rule_type"],
                        suggestion["target"],
                        suggestion.get("suggested_weight"),
                        suggestion.get("evidence_count", 0),
                        status,
                        window_start.isoformat(),
                        window_end.isoformat(),
                        json.dumps(suggestion, ensure_ascii=False),
                        datetime.now(timezone.utc).isoformat() if status == "applied" else None,
                    ),
                )

    def list_learned_rules(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM learned_rules ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def weekly_correction_stats(self, days: int = 7) -> dict[str, Any]:
        corrections = self.list_corrections_for_learning(days=days)
        upward = 0
        downward = 0
        same = 0
        for item in corrections:
            delta = self._priority_index(item["corrected_importance_level"]) - self._priority_index(item["original_importance_level"])
            if delta > 0:
                upward += 1
            elif delta < 0:
                downward += 1
            else:
                same += 1
        return {"days": days, "total_corrections": len(corrections), "upward": upward, "downward": downward, "same_level": same}

    def account_map(self) -> dict[int, AccountConfig]:
        """Return account_id -> AccountConfig, including disabled accounts.

        The evaluation harness replays historical emails and must be able to
        rebuild the per-account rule context even for accounts since disabled.
        """
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM accounts").fetchall()
        return {int(row["id"]): self._row_to_account(row) for row in rows}

    def list_correction_labels(self, days: int | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        """Strong labels: emails a human explicitly corrected.

        recorded_* comes from the EARLIEST correction (what the system actually
        produced before any human touched it); truth_* comes from the LATEST
        correction (the human's final answer).
        """
        clauses = ["EXISTS (SELECT 1 FROM user_corrections uc WHERE uc.email_id = e.id)"]
        params: list[Any] = []
        if days is not None:
            window_start = datetime.now(timezone.utc) - timedelta(days=days)
            clauses.append(
                "(SELECT MAX(uc4.corrected_at) FROM user_corrections uc4 WHERE uc4.email_id = e.id)"
                " >= ?"
            )
            params.append(window_start.isoformat())
        sql = f"""
            SELECT
                e.id AS email_id,
                e.account_id,
                e.subject,
                e.sender_email,
                e.sender_domain,
                e.metadata_json,
                (SELECT uc1.original_importance_level FROM user_corrections uc1
                   WHERE uc1.email_id = e.id ORDER BY uc1.corrected_at ASC, uc1.id ASC LIMIT 1)
                   AS recorded_level,
                (SELECT uc1.original_phishing_risk FROM user_corrections uc1
                   WHERE uc1.email_id = e.id ORDER BY uc1.corrected_at ASC, uc1.id ASC LIMIT 1)
                   AS recorded_phishing,
                (SELECT uc2.corrected_importance_level FROM user_corrections uc2
                   WHERE uc2.email_id = e.id ORDER BY uc2.corrected_at DESC, uc2.id DESC LIMIT 1)
                   AS truth_level,
                (SELECT uc2.corrected_phishing_risk FROM user_corrections uc2
                   WHERE uc2.email_id = e.id ORDER BY uc2.corrected_at DESC, uc2.id DESC LIMIT 1)
                   AS truth_phishing,
                (SELECT MAX(uc3.corrected_at) FROM user_corrections uc3 WHERE uc3.email_id = e.id)
                   AS labeled_at
            FROM emails e
            WHERE {" AND ".join(clauses)}
            ORDER BY labeled_at DESC
        """
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        with self.connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def list_accepted_labels(self, min_age_days: int = 3, limit: int = 500) -> list[dict[str, Any]]:
        """Weak labels: classified emails the human saw and never corrected.

        These are NOT verified ground truth. They exist only to detect
        regressions: if a rule change flips many of them, that change is
        touching mail the user had previously left alone.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=min_age_days)
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    e.id AS email_id,
                    e.account_id,
                    e.subject,
                    e.sender_email,
                    e.sender_domain,
                    e.metadata_json,
                    c.importance_level AS truth_level,
                    c.phishing_risk AS truth_phishing,
                    c.source AS recorded_source,
                    c.created_at AS labeled_at
                FROM emails e
                JOIN classifications c ON c.email_id = e.id AND c.is_latest = 1
                WHERE NOT EXISTS (SELECT 1 FROM user_corrections uc WHERE uc.email_id = e.id)
                  AND c.source <> 'manual'
                  AND datetime(c.created_at) <= datetime(?)
                ORDER BY datetime(c.created_at) DESC
                LIMIT ?
                """,
                (cutoff.isoformat(), int(limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    def classification_distribution(self) -> dict[str, Any]:
        """Distribution of the current latest classification across all emails."""
        with self.connect() as conn:
            levels = conn.execute(
                """
                SELECT importance_level AS key, COUNT(*) AS total
                FROM classifications WHERE is_latest = 1
                GROUP BY importance_level
                """
            ).fetchall()
            risks = conn.execute(
                """
                SELECT phishing_risk AS key, COUNT(*) AS total
                FROM classifications WHERE is_latest = 1
                GROUP BY phishing_risk
                """
            ).fetchall()
            sources = conn.execute(
                """
                SELECT source AS key, COUNT(*) AS total
                FROM classifications WHERE is_latest = 1
                GROUP BY source
                """
            ).fetchall()
        return {
            "levels": {row["key"]: int(row["total"]) for row in levels},
            "phishing_risks": {row["key"]: int(row["total"]) for row in risks},
            "sources": {row["key"]: int(row["total"]) for row in sources},
        }

    @staticmethod
    def _priority_index(level: str) -> int:
        return {"P3": 0, "P2": 1, "P1": 2}.get(level, 0)

    @staticmethod
    def _resolve_timezone(tz: tzinfo | str) -> tzinfo:
        if isinstance(tz, tzinfo):
            return tz
        try:
            return ZoneInfo(str(tz))
        except (ZoneInfoNotFoundError, ValueError):
            fallback = datetime.now().astimezone().tzinfo
            return fallback or timezone.utc

    @staticmethod
    def _local_day_start_utc(value: str, zone: tzinfo, offset_days: int = 0) -> str:
        """UTC instant (SQLite datetime text) of local 00:00 on `value` + offset_days."""
        day = date.fromisoformat(str(value).strip()[:10]) + timedelta(days=offset_days)
        local_midnight = datetime.combine(day, time.min, tzinfo=zone)
        return local_midnight.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _row_to_account(row: sqlite3.Row) -> AccountConfig:
        payload = dict(row)
        return AccountConfig(
            name=payload["name"],
            email_address=payload["email_address"],
            username=payload["username"],
            imap_host=payload["imap_host"],
            imap_port=int(payload["imap_port"]),
            password=payload.get("password") or "",
            login_mode=payload["login_mode"],
            enabled=bool(payload["enabled"]),
            folder=payload.get("folder") or "INBOX",
            use_ssl=bool(payload.get("use_ssl", 1)),
            vip_senders=json.loads(payload.get("vip_senders_json") or "[]"),
            vip_domains=json.loads(payload.get("vip_domains_json") or "[]"),
            whitelist_senders=json.loads(payload.get("whitelist_senders_json") or "[]"),
            whitelist_domains=json.loads(payload.get("whitelist_domains_json") or "[]"),
            blacklist_senders=json.loads(payload.get("blacklist_senders_json") or "[]"),
            blacklist_domains=json.loads(payload.get("blacklist_domains_json") or "[]"),
        )

    @staticmethod
    def _row_to_email_dict(row: sqlite3.Row) -> dict[str, Any]:
        payload = dict(row)
        return {
            "email_id": int(payload["id"]),
            "account_id": int(payload["account_id"]),
            "account_name": payload["account_name"],
            "account_email": payload["account_email"],
            "uid": payload["uid"],
            "message_id": payload["message_id"],
            "message_hash": payload["message_hash"],
            "thread_key": payload["thread_key"],
            "subject": payload["subject"],
            "normalized_subject": payload["normalized_subject"],
            "sender_name": payload["sender_name"],
            "sender_email": payload["sender_email"],
            "sender_domain": payload["sender_domain"],
            "reply_to": payload["reply_to"],
            "sent_at": payload["sent_at"],
            "received_at": payload["received_at"],
            "body_preview": payload["body_preview"],
            "body_text": payload["body_text"],
            "has_html": bool(payload["has_html"]),
            "unread": bool(payload["unread"]),
            "metadata": json.loads(payload["metadata_json"]),
            "classification_id": int(payload["classification_id"]),
            "importance_level": payload["importance_level"],
            "score": int(payload["score"]),
            "reason": payload["reason"],
            "action_suggestion": payload["action_suggestion"],
            "phishing_risk": payload["phishing_risk"],
            "category_tags": json.loads(payload["category_tags_json"]),
            "phishing_reasons": json.loads(payload["phishing_reasons_json"]),
            "rule_hits": json.loads(payload["rule_hits_json"]),
            "source": payload["source"],
            "model_name": payload["model_name"],
            "confidence": payload["confidence"],
            "latest_corrected_importance_level": payload.get("latest_corrected_importance_level"),
        }
