"""Admin case queue: list, inspect, triage, review, approve and send."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import assert_may_see_case, require
from ..models import Case, CaseStatus, Channel, Role, User
from ..schemas import (
    ApproveRequest,
    AssignRequest,
    CaseCreateInternal,
    CaseDetail,
    CaseSummary,
    DraftSave,
    NoteRequest,
)
from ..serializers import case_detail, case_summary
from ..services import cases as case_service
from ..services.mail.outbound import ApprovalGateError

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin/cases", tags=["admin:cases"])

OPEN_STATUSES = (
    CaseStatus.received,
    CaseStatus.analyzing,
    CaseStatus.analysis_failed,
    CaseStatus.awaiting_review,
    CaseStatus.changes_requested,
    CaseStatus.routed_compliance,
    CaseStatus.approved,
    CaseStatus.send_failed,
)


def _load(db: Session, case_id: str, user: User) -> Case:
    case = db.get(Case, case_id) or case_service.find_by_reference(db, case_id)
    if case is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Case not found."
        )
    assert_may_see_case(user, case)
    return case


@router.get("", response_model=list[CaseSummary])
def list_cases(
    db: Session = Depends(get_db),
    user: User = Depends(require("case.view")),
    status_filter: str | None = Query(default=None, alias="status"),
    category: str | None = None,
    routing: str | None = None,
    severity: str | None = None,
    search: str | None = None,
    scope: str = Query(default="all", pattern="^(all|open|mine|overdue)$"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[CaseSummary]:
    query = select(Case).order_by(Case.received_at.desc())

    # Data-protection cases stay out of every other role's queue. Applied as a
    # SQL predicate so paging and counts stay correct.
    unrestricted = user.role in {Role.dpo, Role.admin}
    if not unrestricted:
        query = query.where(Case.is_restricted.is_(False))

    if status_filter:
        try:
            query = query.where(Case.status == CaseStatus(status_filter))
        except ValueError:
            raise HTTPException(400, f"Unknown status {status_filter!r}.") from None
    if category:
        query = query.where(Case.category == category)
    if routing:
        query = query.where(Case.routing == routing)
    if severity:
        query = query.where(Case.severity == severity)
    if scope == "open":
        query = query.where(Case.status.in_(OPEN_STATUSES))
    elif scope == "mine":
        query = query.where(Case.assigned_to_id == user.id)
    elif scope == "overdue":
        ids = case_service.overdue_case_ids(db, include_restricted=unrestricted)
        if not ids:
            return []
        query = query.where(Case.id.in_(ids))
    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(
            or_(
                Case.reference.ilike(pattern),
                Case.complainant_email.ilike(pattern),
                Case.complaint_text.ilike(pattern),
            )
        )

    rows = db.execute(query.limit(limit).offset(offset)).scalars().all()
    return [case_summary(row) for row in rows]


@router.get("/stats")
def case_stats(
    db: Session = Depends(get_db), user: User = Depends(require("case.view"))
) -> dict:
    # The dashboard tiles obey the same restriction as the queue behind them.
    unrestricted = user.role in {Role.dpo, Role.admin}
    counts = case_service.dashboard_counts(db, include_restricted=unrestricted)
    overdue = case_service.overdue_case_ids(db, include_restricted=unrestricted)
    awaiting = (
        counts[CaseStatus.awaiting_review.value]
        + counts[CaseStatus.changes_requested.value]
    )
    return {
        "counts": counts,
        "overdue": len(overdue),
        "awaitingReview": awaiting,
        "routedToCompliance": counts[CaseStatus.routed_compliance.value],
        "sent": counts[CaseStatus.sent.value],
        "open": sum(counts[s.value] for s in OPEN_STATUSES),
    }


@router.post("", response_model=CaseDetail, status_code=status.HTTP_201_CREATED)
def create_case(
    payload: CaseCreateInternal,
    db: Session = Depends(get_db),
    user: User = Depends(require("case.analyze")),
) -> CaseDetail:
    """Agent console intake — for complaints that arrive by phone or post."""
    case = case_service.create_case(
        db,
        complaint_text=payload.complaint,
        complainant_email=str(payload.email),
        complainant_name=payload.fullName,
        reply_language=payload.language,
        channel=Channel.agent_console,
        actor=user,
    )
    if payload.analyzeNow:
        case_service.analyze_case(db, case, actor=user, reason="manual_intake")
    db.commit()
    return case_detail(db, case, user)


@router.get("/{case_id}", response_model=CaseDetail)
def get_case(
    case_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require("case.view")),
) -> CaseDetail:
    return case_detail(db, _load(db, case_id, user), user)


@router.post("/{case_id}/analyze", response_model=CaseDetail)
def analyze(
    case_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require("case.analyze")),
) -> CaseDetail:
    case = _load(db, case_id, user)
    try:
        case_service.analyze_case(db, case, actor=user, reason="regenerate")
    except case_service.CaseError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    db.commit()
    return case_detail(db, case, user)


@router.put("/{case_id}/draft", response_model=CaseDetail)
def save_draft(
    case_id: str,
    payload: DraftSave,
    db: Session = Depends(get_db),
    user: User = Depends(require("case.edit_draft")),
) -> CaseDetail:
    case = _load(db, case_id, user)
    try:
        case_service.save_draft(db, case, payload.body, user)
    except case_service.CaseError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    db.commit()
    return case_detail(db, case, user)


@router.post("/{case_id}/approve", response_model=CaseDetail)
def approve(
    case_id: str,
    payload: ApproveRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require("case.approve_send")),
) -> CaseDetail:
    """Approve the reply and deliver it to the complainant's address.

    Both guards that matter are server-side: the permission dependency above,
    and the gate inside the case service that refuses to hand anything to a
    transport without a persisted approval record.
    """
    case = _load(db, case_id, user)
    try:
        case_service.approve_and_send(
            db, case, body=payload.body, actor=user, channel="admin_ui"
        )
    except (case_service.CaseError, ApprovalGateError) as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    db.commit()
    return case_detail(db, case, user)


@router.post("/{case_id}/request-changes", response_model=CaseDetail)
def request_changes(
    case_id: str,
    payload: NoteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require("case.request_changes")),
) -> CaseDetail:
    case = _load(db, case_id, user)
    try:
        case_service.request_changes(db, case, payload.note, user)
    except case_service.CaseError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    db.commit()
    return case_detail(db, case, user)


@router.post("/{case_id}/route-compliance", response_model=CaseDetail)
def route_compliance(
    case_id: str,
    payload: NoteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require("case.route_compliance")),
) -> CaseDetail:
    case = _load(db, case_id, user)
    try:
        case_service.route_to_compliance(db, case, payload.note, user)
    except case_service.CaseError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    db.commit()
    return case_detail(db, case, user)


@router.post("/{case_id}/assign", response_model=CaseDetail)
def assign(
    case_id: str,
    payload: AssignRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require("case.assign")),
) -> CaseDetail:
    case = _load(db, case_id, user)
    assignee = db.get(User, payload.userId) if payload.userId else None
    if payload.userId and assignee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such user.")
    case_service.assign_case(db, case, assignee, user)
    db.commit()
    return case_detail(db, case, user)


@router.post("/{case_id}/close", response_model=CaseDetail)
def close(
    case_id: str,
    payload: NoteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require("case.close")),
) -> CaseDetail:
    case = _load(db, case_id, user)
    case_service.close_case(db, case, payload.note, user)
    db.commit()
    return case_detail(db, case, user)
