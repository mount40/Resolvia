"""Unauthenticated endpoints: the complaint form and its receipt lookup."""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Channel
from ..rules import get_rulebook
from ..schemas import (
    ComplaintReceipt,
    ComplaintStatusPublic,
    ComplaintSubmission,
    SampleComplaint,
)
from ..seed_data import SAMPLE_COMPLAINTS
from ..services import cases as case_service

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/public", tags=["public"])


@router.post(
    "/complaints", response_model=ComplaintReceipt, status_code=status.HTTP_201_CREATED
)
def submit_complaint(
    payload: ComplaintSubmission,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
) -> ComplaintReceipt:
    """Register a complaint, answer immediately, then triage.

    The model call takes tens of seconds with thinking enabled, and nothing
    the customer sees depends on it: they get a reference and a fixed
    acknowledgement of receipt either way. So registration is committed and
    the receipt returned first, and the analysis runs afterwards on its own
    session. The case appears in the queue as "received" and flips to
    "awaiting review" when it completes.
    """
    case = case_service.create_case(
        db,
        complaint_text=payload.complaint,
        complainant_email=str(payload.email),
        complainant_name=payload.fullName,
        reply_language=payload.language,
        channel=Channel.web_form,
        actor_label=f"public-form <{payload.email}>",
    )
    case_service.record_event(
        db,
        "contact_consent_given",
        case=case,
        actor_label=f"public-form <{payload.email}>",
        detail={"channel": "email"},
    )
    db.commit()

    # Queued, not awaited: this runs after the response has been sent.
    background.add_task(case_service.analyze_case_detached, case.id, "intake")

    if payload.language == "bg":
        message = (
            "Жалбата Ви е регистрирана. Ще получите писмен отговор след преглед "
            "от служител. Запазете референтния номер."
        )
    else:
        message = (
            "Your complaint has been registered. You will receive a written reply "
            "once a member of staff has reviewed it. Please keep your reference."
        )

    return ComplaintReceipt(
        reference=case.reference,
        status=case.status.value,
        receivedAt=case.received_at,
        acknowledgementSent=settings.send_acknowledgements,
        message=message,
    )


@router.get("/complaints/{reference}", response_model=ComplaintStatusPublic)
def complaint_status(
    reference: str, email: str, db: Session = Depends(get_db)
) -> ComplaintStatusPublic:
    """Status lookup for a customer.

    Both the reference and the submitting email address are required, and the
    response carries no internal fields — no category, severity, summary or
    draft.
    """
    case = case_service.find_by_reference(db, reference)
    if case is None or case.complainant_email != email.strip().lower():
        # One message for both cases so this cannot be used to enumerate
        # references or confirm an address.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No complaint matches that reference and email address.",
        )
    return ComplaintStatusPublic(
        reference=case.reference,
        status=case.status.value,
        receivedAt=case.received_at,
        deadlineDate=case.deadline_date,
        replySentAt=case.sent_at,
    )


@router.get("/samples", response_model=list[SampleComplaint])
def samples() -> list[SampleComplaint]:
    return [
        SampleComplaint(
            id=item["id"],
            label=item["label"],
            categoryHint=item["category_hint"],
            text=item["text"],
        )
        for item in SAMPLE_COMPLAINTS
    ]


@router.get("/rules")
def public_rules() -> dict:
    """Category labels and deadlines, so the public form can explain itself."""
    book = get_rulebook()
    return {
        "version": book.version,
        "disclaimer": book.disclaimer,
        "categories": [
            {"key": c.key, "labelBg": c.label_bg, "labelEn": c.label_en}
            for c in book.categories.values()
        ],
    }
