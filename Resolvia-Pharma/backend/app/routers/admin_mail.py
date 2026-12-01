"""Mail console: the outbox, the inbound log, and a manual poll trigger.

Everything here works against the local filesystem channels by default, which
is what makes the email side demonstrable on a machine with no mail server.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from email.utils import make_msgid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..deps import require
from ..models import InboundEmail, OutboundEmail, User
from ..schemas import EmailOut, InboundEmailOut, MaildropDrop, PollResult
from ..serializers import email_channel_status, email_out, inbound_out
from ..services import cases as case_service
from ..services.mail import inbound as inbound_service

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin/mail", tags=["admin:mail"])


@router.get("/status")
def mail_status(_: User = Depends(require("mail.view"))) -> dict:
    return email_channel_status()


@router.get("/outbox", response_model=list[EmailOut])
def outbox(
    db: Session = Depends(get_db),
    _: User = Depends(require("mail.view")),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[EmailOut]:
    rows = db.execute(
        select(OutboundEmail).order_by(OutboundEmail.seq.desc()).limit(limit)
    ).scalars()
    return [email_out(row) for row in rows]


@router.get("/inbox", response_model=list[InboundEmailOut])
def inbox(
    db: Session = Depends(get_db),
    _: User = Depends(require("mail.view")),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[InboundEmailOut]:
    rows = db.execute(
        select(InboundEmail).order_by(InboundEmail.seq.desc()).limit(limit)
    ).scalars()
    return [inbound_out(row) for row in rows]


@router.post("/poll", response_model=PollResult)
def poll(
    db: Session = Depends(get_db),
    user: User = Depends(require("mail.poll")),
) -> PollResult:
    """Fetch and ingest whatever is waiting on the inbound channel."""
    outcome = inbound_service.poll_once(db)
    case_service.record_event(
        db, "inbound_poll", actor=user, detail=outcome.as_dict()
    )
    db.commit()
    return PollResult(**outcome.as_dict())


@router.post("/maildrop", status_code=status.HTTP_201_CREATED)
def write_to_maildrop(
    payload: MaildropDrop,
    user: User = Depends(require("mail.poll")),
) -> dict:
    """Write a message into the local maildrop.

    This is the test harness for the inbound channel: it produces exactly the
    same .eml file a mail server would deliver, so the poller path is
    exercised end to end without one.
    """
    if settings.email_inbound_backend != "maildrop":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "The maildrop test harness only applies when the inbound backend is "
            f"'maildrop' (currently {settings.email_inbound_backend!r}).",
        )

    from email.message import EmailMessage
    from email.utils import formataddr, formatdate

    message = EmailMessage()
    message["From"] = formataddr((payload.fromName or "", str(payload.fromAddress)))
    message["To"] = settings.email_from
    message["Subject"] = payload.subject
    message["Message-ID"] = make_msgid(domain="maildrop.invalid")
    message["Date"] = formatdate(localtime=True)
    message.set_content(payload.body)

    settings.maildrop_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    path = settings.maildrop_dir / f"{stamp}-dropped.eml"
    path.write_bytes(bytes(message))
    log.info("%s wrote a test message to %s", user.email, path)
    return {"ok": True, "path": str(path), "hint": "Run a poll to ingest it."}


@router.get("/approval-template")
def approval_template(
    reference: str,
    user: User = Depends(require("mail.view")),
) -> dict:
    """The exact email an approver would send for this case.

    Shown in the UI rather than emailed out, so a reviewer can see the format
    without the secret ever being sent anywhere.
    """
    enabled = settings.allow_email_approvals
    return {
        "enabled": enabled,
        "allowlisted": user.email.lower() in settings.approval_allowlist,
        "to": settings.email_from,
        "subject": f"APPROVE {reference.upper()}",
        "body": "\n".join(
            [
                "Approval-Token: <the value of RESOLVIA_APPROVAL_EMAIL_SECRET>",
                "",
                "--- REPLY BELOW ---",
                "(Leave this section out to approve the stored draft unchanged,",
                "or type a replacement reply here.)",
            ]
        ),
        "caveat": (
            "Email approval authenticates on a sender allowlist plus a shared "
            "secret. Neither survives a spoofed or forwarded message the way a "
            "signed-in session does. Prefer approving in the admin panel; keep "
            "this path for genuine out-of-office cases."
        ),
    }
