"""Audit log, user directory, samples and system status for the admin panel."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..deps import require
from ..models import AuditEvent, Role, User
from ..rules import get_rulebook, reload_rulebook
from ..schemas import AuditEventOut, SampleComplaint, SystemStatus, UserOut
from ..serializers import audit_out, email_channel_status
from ..seed_data import SAMPLE_COMPLAINTS
from ..services.analyzer import analyzer_status

router = APIRouter(prefix="/api/admin", tags=["admin:misc"])

DEMO_LIMITATIONS = [
    "Regulatory deadlines, escalation bodies and the applicable-law text are "
    "illustrative. They need legal review before any real customer-facing use.",
    "The local rule engine classifies on keyword scoring, not a trained model. "
    "It is a stand-in for a real LLM call, not a substitute for one.",
    "Outbound email is written to a local outbox unless SMTP is configured, so "
    "nothing reaches a real recipient in the default setup.",
    "The inbound channel reads a local folder unless IMAP is configured.",
    "Email-based approval relies on a sender allowlist plus a shared secret, "
    "which is weaker than an authenticated session. It is off by default.",
    "Authentication is a local user table, not the company's SSO, and there is no "
    "MFA.",
    "Cases are stored in SQLite with no integration to a case-management "
    "system, and no retention or erasure schedule is enforced.",
]


@router.get("/audit", response_model=list[AuditEventOut])
def audit_log(
    db: Session = Depends(get_db),
    _: User = Depends(require("audit.view")),
    action: str | None = None,
    case_reference: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[AuditEventOut]:
    query = select(AuditEvent).order_by(AuditEvent.seq.desc())
    if action:
        query = query.where(AuditEvent.action == action)
    if case_reference:
        query = query.where(AuditEvent.case_reference == case_reference.upper())
    rows = db.execute(query.limit(limit).offset(offset)).scalars()
    return [audit_out(row) for row in rows]


@router.get("/users", response_model=list[UserOut])
def users(
    db: Session = Depends(get_db),
    _: User = Depends(require("case.view")),
) -> list[UserOut]:
    """Directory used by the assignment picker. No password material."""
    rows = db.execute(select(User).order_by(User.full_name)).scalars()
    return [UserOut.model_validate(row) for row in rows]


@router.get("/samples", response_model=list[SampleComplaint])
def samples(_: User = Depends(require("case.view"))) -> list[SampleComplaint]:
    return [
        SampleComplaint(
            id=item["id"],
            label=item["label"],
            categoryHint=item["category_hint"],
            text=item["text"],
        )
        for item in SAMPLE_COMPLAINTS
    ]


@router.get("/status", response_model=SystemStatus)
def system_status(_: User = Depends(require("settings.view"))) -> SystemStatus:
    return SystemStatus(
        appName=settings.app_name,
        environment=settings.environment,
        analyzer=analyzer_status(),
        rules=get_rulebook().as_public_dict(),
        email=email_channel_status(),
        demoLimitations=DEMO_LIMITATIONS,
    )


@router.post("/rules/reload")
def reload_rules(_: User = Depends(require("user.manage"))) -> dict:
    """Re-read regulatory_rules.json without restarting the service."""
    book = reload_rulebook()
    return {"ok": True, "version": book.version}


@router.get("/roles")
def roles(_: User = Depends(require("settings.view"))) -> list[dict]:
    return [
        {"key": Role.agent.value, "label": "Complaints agent"},
        {"key": Role.compliance.value, "label": "Compliance / QA reviewer"},
        {"key": Role.dpo.value, "label": "Data Protection Officer"},
        {"key": Role.admin.value, "label": "Administrator"},
    ]
