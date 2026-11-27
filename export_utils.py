from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from storage import Storage


def export_records(
    storage: Storage,
    output_path: Path,
    fmt: str,
    filters: dict[str, Any] | None = None,
    limit: int = 5000,
) -> Path:
    filters = filters or {}
    rows = storage.list_email_rows(limit=limit, **filters)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if fmt == "json":
        output_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        return output_path

    if fmt != "csv":
        raise ValueError("仅支持导出 csv 或 json")

    fieldnames = [
        "email_id",
        "account_name",
        "sender_name",
        "sender_email",
        "subject",
        "received_at",
        "importance_level",
        "score",
        "reason",
        "action_suggestion",
        "phishing_risk",
        "category_tags",
        "phishing_reasons",
        "rule_hits",
        "latest_corrected_importance_level",
    ]
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "email_id": row["email_id"],
                    "account_name": row["account_name"],
                    "sender_name": row["sender_name"],
                    "sender_email": row["sender_email"],
                    "subject": row["subject"],
                    "received_at": row["received_at"],
                    "importance_level": row["importance_level"],
                    "score": row["score"],
                    "reason": row["reason"],
                    "action_suggestion": row["action_suggestion"],
                    "phishing_risk": row["phishing_risk"],
                    "category_tags": " | ".join(row["category_tags"]),
                    "phishing_reasons": " | ".join(row["phishing_reasons"]),
                    "rule_hits": json.dumps(row["rule_hits"], ensure_ascii=False),
                    "latest_corrected_importance_level": row["latest_corrected_importance_level"] or "",
                }
            )
    return output_path
