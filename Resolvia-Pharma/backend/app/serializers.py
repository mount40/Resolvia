"""Model to API-shape conversion.

Kept out of the routers so the case shape is defined exactly once.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from .models import AuditEvent, Case, InboundEmail, OutboundEmail, PolicyDocument, User
from .rules import get_rulebook
from .schemas import (
    AuditEventOut,
    CaseDetail,
    CaseSummary,
    EmailOut,
    InboundEmailOut,
    PolicyOut,
    PolicyRevisionOut,
)
from .security import has_permission
from .services import cases as case_service
from .services.mail import outbound

EXCERPT_LENGTH = 180


def _enum(value) -> str | None:
    if value is None:
        return None
    return getattr(value, "value", value)


def case_summary(case: Case) -> CaseSummary:
    sla = case_service.live_sla(case)
    label = (
        get_rulebook().category(case.category).label(case.reply_language)
        if case.category
        else None
    )
    text = case.complaint_text.strip().replace("\n", " ")
    return CaseSummary(
        id=case.id,
        reference=case.reference,
        status=_enum(case.status),
        channel=_enum(case.channel),
        category=case.category,
        categoryLabel=label,
        severity=_enum(case.severity),
        routing=_enum(case.routing),
        regulatoryFlags=case.regulatory_flags or [],
        complainantEmail=case.complainant_email,
        complainantName=case.complainant_name,
        replyLanguage=case.reply_language,
        detectedLanguage=case.detected_language,
        receivedAt=case.received_at,
        deadlineDate=case.deadline_date,
        daysRemaining=sla["daysRemaining"] if sla else None,
        urgency=sla["urgency"] if sla else None,
        assignedTo=case.assigned_to.label if case.assigned_to else None,
        confidence=case.confidence,
        excerpt=text[:EXCERPT_LENGTH] + ("…" if len(text) > EXCERPT_LENGTH else ""),
    )


def approval_block_reason(db: Session, case: Case, user: User) -> str | None:
    """Why the Approve button is disabled, in the reviewer's words.

    This mirrors the server-side gate rather than replacing it; the same
    conditions are re-checked in outbound.send_case_reply at send time.
    """
    from .models import CaseStatus, Routing

    if not has_permission(user, "case.approve_send"):
        return (
            f"Your role ({user.role.value}) cannot approve customer replies. "
            "A compliance reviewer must approve this case."
        )
    if case.routing is not Routing.auto_draft:
        return "This case is routed to a human owner; there is no reply to approve."
    if case.status is CaseStatus.sent:
        return "A reply has already been sent for this case."
    if case.status is CaseStatus.closed:
        return "This case is closed."
    if case.status is CaseStatus.sending:
        return "A send is already in progress."
    if not (case.customer_draft or "").strip():
        return "There is no draft to approve. Re-run the analysis first."
    return None


def case_detail(db: Session, case: Case, user: User) -> CaseDetail:
    summary = case_summary(case).model_dump()
    reason = approval_block_reason(db, case, user)
    return CaseDetail(
        **summary,
        complaintText=case.complaint_text,
        internalSummary=case.internal_summary,
        customerDraft=case.customer_draft,
        handoffNote=case.handoff_note,
        handlingPlan=case.handling_plan or [],
        suggestedReply=case.suggested_reply,
        citedPolicyId=case.cited_policy_id,
        citedPolicyTitle=case.cited_policy_title,
        citedPolicyExcerpt=case.cited_policy_excerpt,
        analyzerName=case.analyzer_name,
        analyzerModel=case.analyzer_model,
        analysisErrorCode=case.analysis_error_code,
        analysisErrorMessage=case.analysis_error_message,
        analyzedAt=case.analyzed_at,
        approvedBy=case.approved_by.label if case.approved_by else None,
        approvedAt=case.approved_at,
        approvalChannel=case.approval_channel,
        sentAt=case.sent_at,
        closedAt=case.closed_at,
        sla=case_service.live_sla(case),
        canApprove=reason is None,
        approvalBlockedReason=reason,
        emails=[email_out(e) for e in case.emails],
        auditTrail=[audit_out(e) for e in case.audit_events],
    )


def email_out(row: OutboundEmail) -> EmailOut:
    return EmailOut(
        id=row.id,
        kind=row.kind,
        status=_enum(row.status),
        backend=row.backend,
        toAddress=row.to_address,
        subject=row.subject,
        bodyText=row.body_text,
        artifactPath=row.artifact_path,
        error=row.error,
        createdAt=row.created_at,
        sentAt=row.sent_at,
    )


def inbound_out(row: InboundEmail) -> InboundEmailOut:
    return InboundEmailOut(
        id=row.id,
        messageId=row.message_id,
        fromAddress=row.from_address,
        fromName=row.from_name,
        toAddress=row.to_address,
        subject=row.subject,
        bodyText=row.body_text,
        kind=_enum(row.kind),
        status=_enum(row.status),
        source=row.source,
        caseReference=row.case.reference if row.case else None,
        note=row.note,
        receivedAt=row.received_at,
        processedAt=row.processed_at,
    )


def audit_out(row: AuditEvent) -> AuditEventOut:
    return AuditEventOut(
        id=row.id,
        caseReference=row.case_reference,
        actorLabel=row.actor_label,
        action=row.action,
        detail=row.detail or {},
        createdAt=row.created_at,
    )


def policy_out(row: PolicyDocument) -> PolicyOut:
    return PolicyOut(
        id=row.id,
        title=row.title,
        text=row.text,
        version=row.version,
        isActive=row.is_active,
        createdAt=row.created_at,
        updatedAt=row.updated_at,
        updatedBy=row.updated_by.label if row.updated_by else None,
        revisionCount=len(row.revisions),
    )


def policy_revision_out(row) -> PolicyRevisionOut:
    return PolicyRevisionOut(
        id=row.id,
        version=row.version,
        title=row.title,
        changeNote=row.change_note,
        createdAt=row.created_at,
        createdBy=row.created_by.label if row.created_by else None,
    )


def email_channel_status() -> dict[str, object]:
    from .config import settings

    transport = outbound.get_transport()
    return {
        "outboundBackend": transport.name,
        "outboundSimulated": transport.name != "smtp",
        "outboxPath": str(settings.outbox_dir),
        "inboundBackend": settings.email_inbound_backend,
        "maildropPath": str(settings.maildrop_dir),
        "pollerEnabled": settings.inbound_poll_enabled,
        "pollSeconds": settings.inbound_poll_seconds,
        "acknowledgementsEnabled": settings.send_acknowledgements,
        "emailApprovalsEnabled": settings.allow_email_approvals,
        "fromAddress": settings.email_from,
    }
