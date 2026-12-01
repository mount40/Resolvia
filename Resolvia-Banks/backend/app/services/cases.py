"""Case lifecycle: intake, analysis, review, approval and delivery.

Every state change goes through this module so that the audit trail and the
approval gate cannot be routed around by adding another endpoint.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import (
    AuditEvent,
    Case,
    CaseSequence,
    CaseStatus,
    Channel,
    PolicyDocument,
    Routing,
    Severity,
    User,
)
from ..rules import get_rulebook
from .analyzer import (
    AnalysisRequest,
    AnalyzerError,
    PolicyDoc,
    get_analyzer,
    validate_result,
)
from .mail import outbound

log = logging.getLogger(__name__)


class CaseError(Exception):
    """A case transition was requested that the current state does not allow."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; the SLA maths needs them aware."""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


def record_event(
    db: Session,
    action: str,
    *,
    case: Case | None = None,
    actor: User | None = None,
    actor_label: str | None = None,
    detail: dict | None = None,
) -> AuditEvent:
    event = AuditEvent(
        case_id=case.id if case else None,
        case_reference=case.reference if case else None,
        actor_id=actor.id if actor else None,
        actor_label=actor_label or (actor.label if actor else "system"),
        action=action,
        detail=detail or {},
    )
    db.add(event)
    db.flush()
    return event


# ---------------------------------------------------------------------------
# Intake
# ---------------------------------------------------------------------------


def next_reference(db: Session) -> tuple[str, int, int]:
    """Allocate the next BG-BNK-{year}-{4 digits} reference for this year."""
    year = utcnow().year
    row = db.get(CaseSequence, year, with_for_update=False)
    if row is None:
        row = CaseSequence(year=year, last_seq=0)
        db.add(row)
        db.flush()
    row.last_seq += 1
    db.flush()
    reference = get_rulebook().case_id_format.format(year=year, seq=row.last_seq)
    return reference, year, row.last_seq


def create_case(
    db: Session,
    *,
    complaint_text: str,
    complainant_email: str,
    complainant_name: str | None = None,
    reply_language: str = "bg",
    channel: Channel = Channel.web_form,
    actor: User | None = None,
    actor_label: str | None = None,
    send_acknowledgement: bool = True,
) -> Case:
    reference, year, sequence = next_reference(db)
    case = Case(
        reference=reference,
        year=year,
        sequence=sequence,
        channel=channel,
        complainant_email=complainant_email.strip().lower(),
        complainant_name=(complainant_name or "").strip() or None,
        complaint_text=complaint_text.strip(),
        reply_language="bg" if reply_language == "bg" else "en",
        status=CaseStatus.received,
    )
    db.add(case)
    db.flush()

    record_event(
        db,
        "case_created",
        case=case,
        actor=actor,
        actor_label=actor_label,
        detail={"channel": channel.value, "length": len(case.complaint_text)},
    )

    if send_acknowledgement:
        email = outbound.send_acknowledgement(db, case)
        if email is not None:
            record_event(
                db,
                "acknowledgement_sent",
                case=case,
                actor_label="system",
                detail={
                    "to": email.to_address,
                    "status": email.status.value,
                    "backend": email.backend,
                },
            )
    return case


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------


def analyze_case_detached(case_id: str, reason: str = "background") -> None:
    """Run the analysis outside a request, on its own session.

    Intake commits and answers the customer straight away; the model call --
    tens of seconds with thinking enabled -- happens after the response has
    been sent. Nothing customer-facing depends on the result, so a failure
    here leaves the case in the queue for a human rather than surfacing to
    whoever submitted it.
    """
    from ..db import session_scope

    try:
        with session_scope() as db:
            case = db.get(Case, case_id)
            if case is None:
                log.warning("background analysis: case %s vanished", case_id)
                return
            analyze_case(db, case, actor_label="system", reason=reason)
    except Exception:
        # session_scope already rolled back. The case keeps whatever status it
        # had, and the sweep below or a manual re-run picks it up.
        log.exception("background analysis failed for case %s", case_id)


def requeue_stranded_analyses(db: Session) -> int:
    """Reset cases left mid-analysis by a restart.

    A case is moved to "analyzing" before the model is called, so a process
    that dies in between would strand it there forever. Called at startup.
    """
    stranded = (
        db.execute(select(Case).where(Case.status == CaseStatus.analyzing))
        .scalars()
        .all()
    )
    for case in stranded:
        case.status = CaseStatus.received
        record_event(
            db,
            "analysis_requeued",
            case=case,
            actor_label="system",
            detail={"reason": "process restarted mid-analysis"},
        )
    if stranded:
        db.flush()
        log.warning(
            "requeued %d case(s) left mid-analysis: %s",
            len(stranded),
            ", ".join(c.reference for c in stranded),
        )
    return len(stranded)


def _policy_docs(db: Session) -> list[PolicyDoc]:
    rows = db.execute(
        select(PolicyDocument)
        .where(PolicyDocument.is_active.is_(True))
        .order_by(PolicyDocument.title)
    ).scalars()
    return [PolicyDoc(id=r.id, title=r.title, text=r.text) for r in rows]


def _apply_sla(case: Case) -> None:
    rulebook = get_rulebook()
    if not case.category:
        return
    sla = rulebook.compute_sla(
        case.category, _aware(case.received_at) or utcnow(), case.reply_language
    )
    case.deadline_date = sla.deadline_date
    case.deadline_days = sla.deadline_days
    case.escalation_body = sla.escalation_body
    case.secondary_ceiling_date = sla.secondary_ceiling_date


def _substitute_placeholders(text: str | None, case: Case) -> str | None:
    if not text:
        return text
    deadline = case.deadline_date.isoformat() if case.deadline_date else "—"
    return (
        text.replace("{{deadline_date}}", deadline)
        .replace("{{case_reference}}", case.reference)
    )


def analyze_case(
    db: Session,
    case: Case,
    *,
    actor: User | None = None,
    actor_label: str | None = None,
    reason: str = "initial",
) -> Case:
    """Run the configured analyzer and write the result onto the case."""
    if case.status in (CaseStatus.sent, CaseStatus.closed):
        raise CaseError("A sent or closed case cannot be re-analyzed.")

    case.status = CaseStatus.analyzing
    case.analysis_error_code = None
    case.analysis_error_message = None

    # Commit here, and again after the model answers, rather than wrapping the
    # whole thing in one transaction. SQLite takes a write lock on the first
    # write and holds it until commit, so a single transaction spanning the
    # model call would block every other writer -- including signing in -- for
    # the tens of seconds that call takes.
    db.commit()

    policies = _policy_docs(db)
    request = AnalysisRequest(
        complaint_text=case.complaint_text,
        language=case.reply_language,
        policies=policies,
        complainant_email=case.complainant_email,
        complainant_name=case.complainant_name,
        case_reference=case.reference,
        channel=case.channel.value,
    )
    # Policies are plain dataclasses by now, so nothing below needs the
    # database. End the read transaction before the slow part.
    db.commit()

    analyzer = get_analyzer()
    try:
        result = validate_result(
            analyzer.analyze(request), policies, request.complaint_text
        )
    except Exception as exc:
        # A complaint must never be lost because the analyzer misbehaved. An
        # unexpected fault is recorded against the case as a failed analysis,
        # exactly like a declared AnalyzerError, so the case stays in the queue
        # for a human instead of surfacing as a 500 at intake.
        if not isinstance(exc, AnalyzerError):
            log.exception("analyzer raised an unexpected error for %s", case.reference)
            exc = AnalyzerError("unknown", f"{type(exc).__name__}: {exc}")
        case.status = CaseStatus.analysis_failed
        case.analysis_error_code = exc.code
        case.analysis_error_message = exc.human_message
        db.flush()
        record_event(
            db,
            "analysis_failed",
            case=case,
            actor=actor,
            actor_label=actor_label,
            detail={"code": exc.code, "detail": exc.detail, "reason": reason},
        )
        db.commit()
        log.warning("analysis failed for %s: %s", case.reference, exc)
        return case

    case.category = result.category
    case.severity = Severity(result.severity)
    case.regulatory_flags = result.regulatory_flags
    case.routing = Routing(result.routing)
    case.confidence = result.confidence
    case.cited_policy_id = result.cited_policy_id
    case.cited_policy_title = result.cited_policy_title
    case.cited_policy_excerpt = result.cited_policy_excerpt or None
    case.internal_summary = result.internal_summary
    case.handoff_note = result.handoff_note
    case.handling_plan = result.handling_plan
    case.suggested_reply = result.suggested_reply
    case.analyzer_name = result.analyzer_name
    case.analyzer_model = result.analyzer_model

    # Reply in the language the customer wrote in, not in whatever the form
    # defaulted to. Only bg and en have envelope templates; for anything else
    # the generated body is still in their language.
    if result.detected_language:
        case.detected_language = result.detected_language
        primary = result.detected_language.split("-")[0]
        if primary in {"bg", "en"}:
            case.reply_language = primary
    case.analyzed_at = utcnow()
    case.refresh_restriction()

    _apply_sla(case)
    case.customer_draft = _substitute_placeholders(result.customer_draft, case)
    case.internal_summary = _substitute_placeholders(case.internal_summary, case)
    case.handoff_note = _substitute_placeholders(case.handoff_note, case)
    case.suggested_reply = _substitute_placeholders(case.suggested_reply, case)
    case.handling_plan = [
        {
            "title": _substitute_placeholders(step["title"], case),
            "detail": _substitute_placeholders(step["detail"], case),
            "checklist": [
                _substitute_placeholders(item, case) for item in step["checklist"]
            ],
        }
        for step in case.handling_plan
    ]

    # A re-analysis must not silently discard a recorded approval.
    case.approved_by_id = None
    case.approved_at = None
    case.approved_body = None
    case.approval_channel = None

    case.status = (
        CaseStatus.awaiting_review
        if case.routing is Routing.auto_draft
        else CaseStatus.routed_compliance
    )
    db.flush()

    record_event(
        db,
        "analysis_completed",
        case=case,
        actor=actor,
        actor_label=actor_label,
        detail={
            "reason": reason,
            "category": case.category,
            "severity": result.severity,
            "routing": result.routing,
            "confidence": result.confidence,
            "flags": result.regulatory_flags,
            "citedPolicyTitle": case.cited_policy_title,
            "planSteps": len(case.handling_plan),
            "analyzer": result.analyzer_name,
        },
    )
    db.commit()
    return case


# ---------------------------------------------------------------------------
# Review actions
# ---------------------------------------------------------------------------


def save_draft(db: Session, case: Case, body: str, actor: User) -> Case:
    if case.routing is not Routing.auto_draft:
        raise CaseError("This case has no customer draft to edit.")
    if case.status in (CaseStatus.sent, CaseStatus.closed, CaseStatus.sending):
        raise CaseError("This case can no longer be edited.")
    case.customer_draft = body
    # Editing after an approval invalidates that approval.
    if case.approved_at is not None:
        case.approved_by_id = None
        case.approved_at = None
        case.approved_body = None
        case.approval_channel = None
        case.status = CaseStatus.awaiting_review
    db.flush()
    record_event(db, "draft_edited", case=case, actor=actor, detail={"length": len(body)})
    return case


def request_changes(db: Session, case: Case, note: str, actor: User) -> Case:
    if case.status in (CaseStatus.sent, CaseStatus.closed):
        raise CaseError("This case is already finalised.")
    case.status = CaseStatus.changes_requested
    case.approved_by_id = None
    case.approved_at = None
    case.approved_body = None
    case.approval_channel = None
    db.flush()
    record_event(db, "changes_requested", case=case, actor=actor, detail={"note": note})
    return case


def route_to_compliance(db: Session, case: Case, note: str, actor: User) -> Case:
    if case.status in (CaseStatus.sent, CaseStatus.closed):
        raise CaseError("This case is already finalised.")
    case.status = CaseStatus.routed_compliance
    case.routing = Routing.human_required
    case.customer_draft = None
    case.approved_by_id = None
    case.approved_at = None
    case.approved_body = None
    db.flush()
    record_event(
        db,
        "routed_to_compliance",
        case=case,
        actor=actor,
        detail={"note": note, "owner": case.escalation_body},
    )
    return case


def assign_case(db: Session, case: Case, assignee: User | None, actor: User) -> Case:
    case.assigned_to_id = assignee.id if assignee else None
    db.flush()
    record_event(
        db,
        "case_assigned",
        case=case,
        actor=actor,
        detail={"assignee": assignee.label if assignee else None},
    )
    return case


def close_case(db: Session, case: Case, note: str, actor: User) -> Case:
    case.status = CaseStatus.closed
    case.closed_at = utcnow()
    db.flush()
    record_event(db, "case_closed", case=case, actor=actor, detail={"note": note})
    return case


# ---------------------------------------------------------------------------
# The approval gate
# ---------------------------------------------------------------------------


def approve_and_send(
    db: Session,
    case: Case,
    *,
    body: str,
    actor: User | None,
    actor_label: str | None = None,
    channel: str = "admin_ui",
) -> Case:
    """Record a human approval, then deliver the reply.

    Ordering matters: the approval is persisted and audited *before* the
    transport is touched, and outbound.send_case_reply independently re-reads
    that stored approval. There is no path that sends without both.
    """
    if case.routing is not Routing.auto_draft:
        raise CaseError(
            "This case is routed to a human owner and has no customer reply to approve."
        )
    if case.status in (CaseStatus.sent, CaseStatus.closed, CaseStatus.sending):
        raise CaseError("This case has already been finalised.")
    body = (body or "").strip()
    if not body:
        raise CaseError("The approved reply cannot be empty.")

    case.customer_draft = body
    case.approved_body = body
    case.approved_by_id = actor.id if actor else None
    case.approved_at = utcnow()
    case.approval_channel = channel
    case.status = CaseStatus.approved
    db.flush()

    label = actor_label or (actor.label if actor else "unknown")
    record_event(
        db,
        "draft_approved",
        case=case,
        actor=actor,
        actor_label=label,
        detail={"channel": channel, "length": len(body)},
    )

    email = outbound.send_case_reply(db, case, label)
    record_event(
        db,
        "reply_sent" if case.status is CaseStatus.sent else "reply_send_failed",
        case=case,
        actor=actor,
        actor_label=label,
        detail={
            "to": email.to_address,
            "status": email.status.value,
            "backend": email.backend,
            "messageId": email.message_id,
            "error": email.error,
        },
    )
    return case


# ---------------------------------------------------------------------------
# Read helpers
# ---------------------------------------------------------------------------


def live_sla(case: Case) -> dict | None:
    """Recompute the SLA at read time so days-remaining is never stale."""
    if not case.category:
        return None
    sla = get_rulebook().compute_sla(
        case.category, _aware(case.received_at) or utcnow(), case.reply_language
    )
    return sla.as_dict()


def dashboard_counts(db: Session, *, include_restricted: bool = True) -> dict[str, int]:
    query = select(Case.status, func.count(Case.id)).group_by(Case.status)
    if not include_restricted:
        query = query.where(Case.is_restricted.is_(False))
    rows = db.execute(query).all()
    counts = {status.value: 0 for status in CaseStatus}
    for status, total in rows:
        counts[status.value] = total
    counts["total"] = sum(counts[s.value] for s in CaseStatus)
    return counts


def overdue_case_ids(db: Session, *, include_restricted: bool = True) -> list[str]:
    today = utcnow().date()
    open_states = (
        CaseStatus.received,
        CaseStatus.analyzing,
        CaseStatus.analysis_failed,
        CaseStatus.awaiting_review,
        CaseStatus.changes_requested,
        CaseStatus.routed_compliance,
        CaseStatus.approved,
        CaseStatus.send_failed,
    )
    query = (
        select(Case.id)
        .where(Case.status.in_(open_states))
        .where(Case.deadline_date.is_not(None))
        .where(Case.deadline_date < today)
    )
    if not include_restricted:
        query = query.where(Case.is_restricted.is_(False))
    return list(db.execute(query).scalars())


def find_by_reference(db: Session, reference: str) -> Case | None:
    return db.execute(
        select(Case).where(Case.reference == reference.strip().upper())
    ).scalar_one_or_none()


def analyzer_settings_snapshot() -> dict[str, object]:
    return {
        "environment": settings.environment,
        "rulesVersion": get_rulebook().version,
        "disclaimer": get_rulebook().disclaimer,
    }
