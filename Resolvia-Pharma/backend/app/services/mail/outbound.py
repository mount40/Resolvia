"""Outbound email transports.

Three backends behind one interface:

* filesystem (default) — writes the RFC 822 message to backend/var/outbox and
  records it as "simulated". Nothing leaves the machine, and the .eml files
  open in any mail client, so the rendered result is inspectable.
* console — logs the message and records it as "simulated".
* smtp — real delivery. Only reachable when RESOLVIA_EMAIL_OUTBOUND_BACKEND is
  set to "smtp" and a host is configured.

The approval gate lives in send_case_reply: a customer-facing reply cannot be
handed to any transport unless the case carries a recorded human approval
(implementation priority #5). Blocking there rather than in the UI is what
makes it a technical gate instead of a convention.
"""

from __future__ import annotations

import logging
import re
import smtplib
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...models import AuditEvent, Case, CaseStatus, EmailStatus, OutboundEmail, Routing
from .messages import RenderedEmail, render_acknowledgement, render_case_reply

log = logging.getLogger(__name__)

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


class SendError(Exception):
    """A transport failed. The OutboundEmail row keeps the detail."""


class ApprovalGateError(Exception):
    """A customer reply was submitted for delivery without a logged approval."""


class Transport(Protocol):
    name: str

    def deliver(self, message: RenderedEmail) -> str | None:
        """Send the message; return an artifact path when one exists."""


class FilesystemTransport:
    """Writes .eml files to var/outbox. The default, and fully offline."""

    name = "filesystem"

    def __init__(self, outbox: Path | None = None) -> None:
        self.outbox = outbox or settings.outbox_dir
        self.outbox.mkdir(parents=True, exist_ok=True)

    def deliver(self, message: RenderedEmail) -> str:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        slug = _SAFE_NAME.sub("-", f"{message.kind}-{message.to_address}")[:80]
        path = self.outbox / f"{stamp}-{slug}.eml"
        path.write_bytes(bytes(message.as_mime()))
        log.info("outbound email written to %s", path)
        return str(path)


class ConsoleTransport:
    """Logs the message instead of sending it."""

    name = "console"

    def deliver(self, message: RenderedEmail) -> None:
        log.info(
            "OUTBOUND EMAIL (not sent)\nTo: %s\nSubject: %s\n\n%s",
            message.to_address,
            message.subject,
            message.body_text,
        )
        return None


class SmtpTransport:
    """Real SMTP delivery. Never selected by the default configuration."""

    name = "smtp"

    def deliver(self, message: RenderedEmail) -> None:
        if not settings.smtp_host:
            raise SendError("RESOLVIA_SMTP_HOST is not set")
        mime = message.as_mime()
        try:
            if settings.smtp_ssl:
                client: smtplib.SMTP = smtplib.SMTP_SSL(
                    settings.smtp_host,
                    settings.smtp_port,
                    timeout=settings.smtp_timeout_seconds,
                )
            else:
                client = smtplib.SMTP(
                    settings.smtp_host,
                    settings.smtp_port,
                    timeout=settings.smtp_timeout_seconds,
                )
            with client:
                client.ehlo()
                if settings.smtp_starttls and not settings.smtp_ssl:
                    client.starttls()
                    client.ehlo()
                if settings.smtp_username:
                    client.login(settings.smtp_username, settings.smtp_password)
                client.send_message(mime)
        except (smtplib.SMTPException, OSError) as exc:
            raise SendError(str(exc)) from exc
        return None


def get_transport() -> Transport:
    backend = settings.email_outbound_backend
    if backend == "smtp":
        return SmtpTransport()
    if backend == "console":
        return ConsoleTransport()
    return FilesystemTransport()


# ---------------------------------------------------------------------------
# Persistence-aware helpers used by the services and routers
# ---------------------------------------------------------------------------


def _record_and_deliver(
    db: Session, case: Case | None, message: RenderedEmail
) -> OutboundEmail:
    transport = get_transport()
    row = OutboundEmail(
        case_id=case.id if case else None,
        message_id=message.message_id,
        to_address=message.to_address,
        from_address=settings.email_from,
        subject=message.subject,
        body_text=message.body_text,
        kind=message.kind,
        backend=transport.name,
        status=EmailStatus.queued,
    )
    db.add(row)
    db.flush()

    try:
        artifact = transport.deliver(message)
    except SendError as exc:
        row.status = EmailStatus.failed
        row.error = str(exc)
        log.warning("email delivery failed for %s: %s", message.to_address, exc)
    else:
        row.artifact_path = artifact
        row.sent_at = datetime.now(timezone.utc)
        # Only the SMTP transport actually puts a message on the wire; the
        # others are recorded as simulated so no one mistakes an outbox file
        # for a delivered email.
        row.status = (
            EmailStatus.sent if transport.name == "smtp" else EmailStatus.simulated
        )
    db.flush()
    return row


def send_acknowledgement(db: Session, case: Case) -> OutboundEmail | None:
    """Fixed receipt for a newly registered complaint. Not a reply."""
    if not settings.send_acknowledgements:
        return None
    return _record_and_deliver(db, case, render_acknowledgement(case))


def has_logged_approval(db: Session, case: Case) -> bool:
    """The gate's precondition: a persisted human approval for this case."""
    if case.approved_by_id is None or case.approved_at is None:
        return False
    event = db.execute(
        select(AuditEvent.id)
        .where(AuditEvent.case_id == case.id)
        .where(AuditEvent.action == "draft_approved")
        .limit(1)
    ).first()
    return event is not None


def send_case_reply(db: Session, case: Case, approver_label: str) -> OutboundEmail:
    """Deliver an approved reply, or refuse.

    Every condition below is checked against stored state, not against what
    the caller claims, so no API route or UI path can bypass it.
    """
    if case.routing is not Routing.auto_draft:
        raise ApprovalGateError(
            "This case is routed to a human owner; it has no customer reply to send."
        )
    if case.status is CaseStatus.sent:
        raise ApprovalGateError("A reply has already been sent for this case.")
    if not has_logged_approval(db, case):
        raise ApprovalGateError(
            "No logged human approval for this case. A reply cannot be sent."
        )
    if not (case.approved_body or "").strip():
        raise ApprovalGateError("The approved reply is empty.")

    case.status = CaseStatus.sending
    db.flush()

    row = _record_and_deliver(
        db, case, render_case_reply(case, case.approved_body, approver_label)
    )

    if row.status is EmailStatus.failed:
        case.status = CaseStatus.send_failed
    else:
        case.status = CaseStatus.sent
        case.sent_at = row.sent_at
    db.flush()
    return row
