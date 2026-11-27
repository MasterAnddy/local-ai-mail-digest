from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from typing import Any


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


@dataclass(slots=True)
class AttachmentInfo:
    filename: str
    content_type: str
    size: int = 0

    @property
    def extension(self) -> str:
        if "." not in self.filename:
            return ""
        return f".{self.filename.rsplit('.', 1)[-1].lower()}"


@dataclass(slots=True)
class EmailMessage:
    account_name: str
    account_email: str
    uid: str
    message_id: str
    thread_key: str
    subject: str
    normalized_subject: str
    sender_name: str
    sender_email: str
    sender_domain: str
    reply_to: str
    to_addresses: list[str]
    cc_addresses: list[str]
    sent_at: datetime | None
    received_at: datetime
    body_text: str
    body_preview: str
    body_hash: str
    has_html: bool = False
    links: list[str] = field(default_factory=list)
    attachments: list[AttachmentInfo] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    in_reply_to: str = ""
    unread: bool = True
    raw_headers: dict[str, str] = field(default_factory=dict)

    def searchable_text(self) -> str:
        return "\n".join(
            [
                self.subject or "",
                self.sender_name or "",
                self.sender_email or "",
                self.body_preview or "",
                self.body_text or "",
            ]
        ).strip()

    def classification_text(self) -> str:
        """Text the keyword rules run against.

        Deliberately excludes sender_email. Matching content keywords against an
        address produced false positives that were measured in review, e.g. the
        advertising keyword "sale" hitting a legitimate "sales@partner.co.jp".
        The address still drives the dedicated sender/domain/VIP rules.
        """
        return "\n".join(
            [
                self.subject or "",
                self.sender_name or "",
                self.body_preview or "",
                self.body_text or "",
            ]
        ).strip()

    def attachment_names(self) -> list[str]:
        return [item.filename for item in self.attachments]

    def to_metadata(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["attachments"] = [asdict(item) for item in self.attachments]
        payload["sent_at"] = self.sent_at.isoformat() if self.sent_at else None
        payload["received_at"] = self.received_at.isoformat()
        return payload

    @classmethod
    def from_metadata(cls, payload: dict[str, Any]) -> "EmailMessage":
        """Rebuild an EmailMessage from a stored to_metadata() dump.

        Used by the evaluation harness to replay historical emails through the
        current classifier without touching IMAP.
        """
        data = dict(payload)
        data["attachments"] = [
            AttachmentInfo(
                filename=item.get("filename", ""),
                content_type=item.get("content_type", ""),
                size=int(item.get("size", 0) or 0),
            )
            for item in (data.get("attachments") or [])
        ]
        data["sent_at"] = _parse_iso_datetime(data.get("sent_at"))
        received_at = _parse_iso_datetime(data.get("received_at"))
        data["received_at"] = received_at or data["sent_at"] or utc_now()
        known = {field_name.name for field_name in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in known})


@dataclass(slots=True)
class RuleHit:
    hit_type: str
    hit_value: str
    weight: float
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PhishingAssessment:
    risk: str
    score: int
    reasons: list[str] = field(default_factory=list)
    indicators: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ClassificationResult:
    importance_level: str
    score: int
    reason: str
    action_suggestion: str
    phishing_risk: str
    category_tags: list[str] = field(default_factory=list)
    phishing_reasons: list[str] = field(default_factory=list)
    rule_hits: list[RuleHit] = field(default_factory=list)
    source: str = "rules"
    model_name: str | None = None
    raw_model_output: dict[str, Any] | None = None
    confidence: float | None = None
    created_at: datetime = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "importance_level": self.importance_level,
            "score": self.score,
            "reason": self.reason,
            "action_suggestion": self.action_suggestion,
            "phishing_risk": self.phishing_risk,
            "category_tags": list(self.category_tags),
            "phishing_reasons": list(self.phishing_reasons),
            "rule_hits": [hit.to_dict() for hit in self.rule_hits],
            "source": self.source,
            "model_name": self.model_name,
            "raw_model_output": self.raw_model_output,
            "confidence": self.confidence,
            "created_at": self.created_at.isoformat(),
        }

