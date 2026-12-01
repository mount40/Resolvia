"""Inbound email channel.

Two things arrive on this channel:

* complaints from customers, which become cases exactly as a web-form
  submission does;
* approval or rejection replies from reviewers, which act on an existing case.

Two sources behind one interface:

* maildrop (default) — reads .eml or .json files dropped into
  backend/var/maildrop. Entirely offline, and the natural way to exercise the
  channel on a machine with no mailbox.
* imap — polls a real mailbox. Only reachable when RESOLVIA_EMAIL_INBOUND_BACKEND
  is set to "imap" and a host is configured.

Approving over email is weaker authentication than approving in the admin UI,
so it is off by default and, when enabled, requires both a sender allowlist and
a shared secret in the message body. See README, "Email approval caveats".
"""

from __future__ import annotations

import email
import hmac
import json
import logging
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parseaddr
from pathlib import Path
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...models import (
    Case,
    Channel,
    InboundEmail,
    InboundKind,
    InboundStatus,
    Role,
    User,
)
from .. import cases as case_service

log = logging.getLogger(__name__)

#: Subject line an approver sends, e.g. "APPROVE BG-BNK-2026-0007".
COMMAND_RE = re.compile(
    r"^\s*(?:re:\s*)*(?P<command>APPROVE|REJECT)\s+(?P<reference>BG-BNK-\d{4}-\d{4})\b",
    re.IGNORECASE,
)
#: Token line the approver must include in the body.
TOKEN_RE = re.compile(r"^\s*Approval-Token\s*:\s*(?P<token>\S+)\s*$", re.MULTILINE)
#: Everything below this marker replaces the stored draft.
REPLY_MARKER = "--- REPLY BELOW ---"


class InboundError(Exception):
    """A message could not be turned into a case or an approval."""


@dataclass
class ParsedMessage:
    """Transport-independent view of one inbound message."""

    message_id: str
    from_address: str
    from_name: str | None
    to_address: str | None
    subject: str
    body_text: str
    source: str = "maildrop"
    artifact_path: str | None = None
    received_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class IngestOutcome:
    processed: int = 0
    complaints: int = 0
    approvals: int = 0
    rejected: int = 0
    skipped: int = 0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "processed": self.processed,
            "complaints": self.complaints,
            "approvals": self.approvals,
            "rejected": self.rejected,
            "skipped": self.skipped,
            "notes": self.notes,
        }


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except (UnicodeDecodeError, LookupError, ValueError):
        return value


def _body_of(message: Message) -> str:
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() == "text/plain" and not part.get_filename():
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                return payload.decode(charset, errors="replace")
        return ""
    payload = message.get_payload(decode=True)
    if payload is None:
        return str(message.get_payload())
    charset = message.get_content_charset() or "utf-8"
    return payload.decode(charset, errors="replace")


def parse_mime(raw: bytes, *, source: str, artifact_path: str | None) -> ParsedMessage:
    message = email.message_from_bytes(raw)
    name, address = parseaddr(_decode(message.get("From")))
    message_id = _decode(message.get("Message-ID")) or f"<generated-{id(raw):x}>"
    return ParsedMessage(
        message_id=message_id,
        from_address=address.strip().lower(),
        from_name=name.strip() or None,
        to_address=parseaddr(_decode(message.get("To")))[1] or None,
        subject=_decode(message.get("Subject")),
        body_text=_body_of(message),
        source=source,
        artifact_path=artifact_path,
    )


def parse_json(raw: bytes, *, source: str, artifact_path: str | None) -> ParsedMessage:
    """Convenience format for hand-written test messages."""
    data = json.loads(raw.decode("utf-8"))
    address = str(data.get("from") or data.get("from_address") or "").strip().lower()
    if not address:
        raise InboundError("json message is missing a 'from' address")
    return ParsedMessage(
        message_id=str(data.get("message_id") or f"<json-{abs(hash(raw)):x}@resolvia.invalid>"),
        from_address=address,
        from_name=data.get("name"),
        to_address=data.get("to"),
        subject=str(data.get("subject") or ""),
        body_text=str(data.get("body") or ""),
        source=source,
        artifact_path=artifact_path,
    )


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------


class InboundSource(Protocol):
    name: str

    def fetch(self) -> list[ParsedMessage]: ...

    def acknowledge(self, message: ParsedMessage, *, ok: bool) -> None: ...


class MaildropSource:
    """Reads files from var/maildrop. Processed files move to _processed."""

    name = "maildrop"

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or settings.maildrop_dir
        self.processed = settings.maildrop_processed_dir
        self.failed = settings.maildrop_failed_dir
        for path in (self.directory, self.processed, self.failed):
            path.mkdir(parents=True, exist_ok=True)

    def fetch(self) -> list[ParsedMessage]:
        found: list[ParsedMessage] = []
        for path in sorted(self.directory.iterdir()):
            if path.is_dir() or path.name.startswith("."):
                continue
            if path.suffix.lower() not in {".eml", ".json", ".txt"}:
                continue
            raw = path.read_bytes()
            try:
                if path.suffix.lower() == ".json":
                    parsed = parse_json(raw, source=self.name, artifact_path=str(path))
                else:
                    parsed = parse_mime(raw, source=self.name, artifact_path=str(path))
            except (InboundError, json.JSONDecodeError, ValueError) as exc:
                log.warning("unparseable maildrop file %s: %s", path.name, exc)
                shutil.move(str(path), str(self.failed / path.name))
                continue
            found.append(parsed)
        return found

    def acknowledge(self, message: ParsedMessage, *, ok: bool) -> None:
        if not message.artifact_path:
            return
        source = Path(message.artifact_path)
        if not source.exists():
            return
        target_dir = self.processed if ok else self.failed
        target = target_dir / source.name
        if target.exists():
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
            target = target_dir / f"{stamp}-{source.name}"
        shutil.move(str(source), str(target))


class ImapSource:
    """Polls a real mailbox. Never selected by the default configuration."""

    name = "imap"

    def fetch(self) -> list[ParsedMessage]:
        if not settings.imap_host:
            raise InboundError("RESOLVIA_IMAP_HOST is not set")
        import imaplib  # local import: unused unless IMAP is configured

        client_cls = imaplib.IMAP4_SSL if settings.imap_ssl else imaplib.IMAP4
        messages: list[ParsedMessage] = []
        client = client_cls(
            settings.imap_host, settings.imap_port, timeout=settings.imap_timeout_seconds
        )
        try:
            client.login(settings.imap_username, settings.imap_password)
            client.select(settings.imap_folder)
            status, data = client.search(None, "UNSEEN")
            if status != "OK":
                raise InboundError(f"IMAP search failed: {status}")
            for uid in data[0].split():
                status, payload = client.fetch(uid, "(RFC822)")
                if status != "OK" or not payload or not isinstance(payload[0], tuple):
                    continue
                parsed = parse_mime(payload[0][1], source=self.name, artifact_path=None)
                parsed.artifact_path = uid.decode()
                messages.append(parsed)
        finally:
            try:
                client.logout()
            except Exception:  # pragma: no cover - best-effort cleanup
                pass
        return messages

    def acknowledge(self, message: ParsedMessage, *, ok: bool) -> None:
        # The fetch above already marks messages \Seen. A production build
        # would move handled mail into a processed folder here.
        return None


def get_source() -> InboundSource | None:
    backend = settings.email_inbound_backend
    if backend == "disabled":
        return None
    if backend == "imap":
        return ImapSource()
    return MaildropSource()


# ---------------------------------------------------------------------------
# Command handling
# ---------------------------------------------------------------------------


def classify(message: ParsedMessage) -> tuple[InboundKind, dict[str, str]]:
    match = COMMAND_RE.match(message.subject or "")
    if match:
        return InboundKind.approval, {
            "command": match.group("command").upper(),
            "reference": match.group("reference").upper(),
        }
    return InboundKind.complaint, {}


def _token_ok(body: str) -> bool:
    expected = settings.approval_email_secret
    if not expected:
        return False
    found = TOKEN_RE.search(body or "")
    if not found:
        return False
    return hmac.compare_digest(found.group("token"), expected)


def _strip_command_body(body: str) -> str | None:
    if REPLY_MARKER not in body:
        return None
    replacement = body.split(REPLY_MARKER, 1)[1]
    replacement = TOKEN_RE.sub("", replacement).strip()
    return replacement or None


def _complaint_subject_prefix(subject: str) -> str:
    cleaned = (subject or "").strip()
    return f"Subject: {cleaned}\n\n" if cleaned else ""


def detect_language(text: str) -> str:
    """Cyrillic anywhere in the message means we reply in Bulgarian."""
    return "bg" if any("Ѐ" <= ch <= "ӿ" for ch in text) else "en"


# ---------------------------------------------------------------------------
# Ingestion
# ---------------------------------------------------------------------------


def _already_seen(db: Session, message_id: str) -> bool:
    return (
        db.execute(
            select(InboundEmail.id).where(InboundEmail.message_id == message_id).limit(1)
        ).first()
        is not None
    )


def _handle_complaint(db: Session, row: InboundEmail, message: ParsedMessage) -> str:
    text = (
        _complaint_subject_prefix(message.subject) + (message.body_text or "")
    ).strip()
    if not text:
        raise InboundError("empty complaint body")
    case = case_service.create_case(
        db,
        complaint_text=text,
        complainant_email=message.from_address,
        complainant_name=message.from_name,
        reply_language=detect_language(text),
        channel=Channel.email,
        actor_label=f"inbound-email <{message.from_address}>",
    )
    case_service.analyze_case(
        db, case, actor_label="inbound-email", reason="email_intake"
    )
    row.case_id = case.id
    return f"{message.from_address} -> {case.reference}"


def _resolve_approver(db: Session, address: str) -> User | None:
    return db.execute(
        select(User)
        .where(User.email == address)
        .where(User.is_active.is_(True))
    ).scalar_one_or_none()


def _handle_approval(
    db: Session, row: InboundEmail, message: ParsedMessage, meta: dict[str, str]
) -> str:
    if not settings.allow_email_approvals:
        raise InboundError(
            "Email approvals are disabled (RESOLVIA_ALLOW_EMAIL_APPROVALS=false)."
        )
    if message.from_address not in settings.approval_allowlist:
        raise InboundError(
            f"{message.from_address} is not in RESOLVIA_APPROVAL_EMAIL_ALLOWLIST."
        )
    if not _token_ok(message.body_text):
        raise InboundError("Missing or incorrect Approval-Token line.")

    reference = meta["reference"]
    case = case_service.find_by_reference(db, reference)
    if case is None:
        raise InboundError(f"No case with reference {reference}.")
    row.case_id = case.id

    approver = _resolve_approver(db, message.from_address)
    if approver is None:
        raise InboundError(
            f"{message.from_address} is allowlisted but has no active user account."
        )
    # The same role check the admin UI goes through.
    if approver.role not in {Role.compliance, Role.admin}:
        raise InboundError(
            f"{approver.email} has role {approver.role.value}, which cannot approve replies."
        )

    if meta["command"] == "REJECT":
        note = _strip_command_body(message.body_text) or "Rejected by email."
        case_service.request_changes(db, case, note, approver)
        return f"{reference} rejected by {approver.email}"

    body = _strip_command_body(message.body_text) or case.customer_draft
    if not body:
        raise InboundError(
            f"{reference} has no draft to approve and the email supplied no replacement."
        )
    case_service.approve_and_send(
        db,
        case,
        body=body,
        actor=approver,
        actor_label=f"{approver.label} (by email)",
        channel="email",
    )
    return f"{reference} approved by {approver.email}"


def ingest_message(db: Session, message: ParsedMessage) -> tuple[InboundEmail, bool]:
    """Store one inbound message and act on it. Returns (row, handled)."""
    kind, meta = classify(message)
    row = InboundEmail(
        message_id=message.message_id,
        from_address=message.from_address,
        from_name=message.from_name,
        to_address=message.to_address,
        subject=message.subject or "",
        body_text=message.body_text or "",
        kind=kind,
        source=message.source,
        artifact_path=message.artifact_path,
        received_at=message.received_at,
    )
    db.add(row)
    db.flush()

    try:
        if kind is InboundKind.approval:
            note = _handle_approval(db, row, message, meta)
        else:
            note = _handle_complaint(db, row, message)
    except Exception as exc:
        # A bad message must not take the poller down; it is parked as
        # rejected with the reason attached for an administrator to read.
        row.status = InboundStatus.rejected
        row.note = str(exc)
        row.processed_at = datetime.now(timezone.utc)
        db.flush()
        case_service.record_event(
            db,
            "inbound_email_rejected",
            actor_label=f"inbound-email <{message.from_address}>",
            detail={"subject": message.subject, "reason": str(exc)},
        )
        log.warning("inbound message rejected (%s): %s", message.subject, exc)
        return row, False

    row.status = InboundStatus.processed
    row.note = note
    row.processed_at = datetime.now(timezone.utc)
    db.flush()
    case_service.record_event(
        db,
        "inbound_email_processed",
        case=db.get(Case, row.case_id) if row.case_id else None,
        actor_label=f"inbound-email <{message.from_address}>",
        detail={"kind": kind.value, "subject": message.subject, "result": note},
    )
    return row, True


def poll_once(db: Session) -> IngestOutcome:
    """Fetch and ingest everything currently waiting on the inbound channel."""
    outcome = IngestOutcome()
    source = get_source()
    if source is None:
        outcome.notes.append("Inbound email is disabled.")
        return outcome

    try:
        messages = source.fetch()
    except Exception as exc:
        outcome.notes.append(f"Fetch failed: {exc}")
        log.warning("inbound fetch failed: %s", exc)
        return outcome

    for message in messages:
        if _already_seen(db, message.message_id):
            outcome.skipped += 1
            source.acknowledge(message, ok=True)
            continue
        row, handled = ingest_message(db, message)
        outcome.processed += 1
        if not handled:
            outcome.rejected += 1
            outcome.notes.append(f"{message.subject or '(no subject)'}: {row.note}")
        elif row.kind is InboundKind.approval:
            outcome.approvals += 1
        else:
            outcome.complaints += 1
        source.acknowledge(message, ok=handled)
        db.commit()

    return outcome
