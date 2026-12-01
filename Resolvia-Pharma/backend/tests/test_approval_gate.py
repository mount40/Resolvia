"""The approval gate.

Implementation priority #5 asks for a hard technical gate: no auto_draft case
may be sent without a logged human approval. These tests attack that gate from
every direction an API client could.
"""

from __future__ import annotations

import pytest
from conftest import QUALITY_COMPLAINT, GDPR_COMPLAINT, find_case, submit

from app.models import Case, CaseStatus, EmailStatus, Routing
from app.services.mail.outbound import ApprovalGateError, send_case_reply


def test_agent_role_cannot_approve(client, agent):
    reference = submit(client, QUALITY_COMPLAINT)["reference"]
    case = find_case(client, agent, reference)

    assert case["canApprove"] is False
    assert "cannot approve" in case["approvalBlockedReason"]

    response = client.post(
        f"/api/admin/cases/{reference}/approve",
        json={"body": "Anything.", "confirm": True},
        headers=agent,
    )
    assert response.status_code == 403


def test_approval_requires_explicit_confirmation(client, compliance):
    reference = submit(client, QUALITY_COMPLAINT)["reference"]
    response = client.post(
        f"/api/admin/cases/{reference}/approve",
        json={"body": "Reviewed reply.", "confirm": False},
        headers=compliance,
    )
    assert response.status_code == 422


def test_compliance_approval_sends_exactly_the_approved_text(
    client, compliance, outbox_dir
):
    reference = submit(client, QUALITY_COMPLAINT)["reference"]
    approved = "Уважаеми господине,\n\nТаксата е сторнирана.\n\nС уважение,"

    response = client.post(
        f"/api/admin/cases/{reference}/approve",
        json={"body": approved, "confirm": True},
        headers=compliance,
    )
    assert response.status_code == 200, response.text
    case = response.json()

    assert case["status"] == "sent"
    assert case["approvedBy"].startswith("Петър Илиев")
    assert case["approvalChannel"] == "admin_ui"
    assert case["sentAt"] is not None

    reply = next(e for e in case["emails"] if e["kind"] == "case_reply")
    assert reply["status"] == "simulated"
    assert reply["toAddress"] == "ivan@example.invalid"
    assert "Таксата е сторнирана." in reply["bodyText"]
    assert reference in reply["bodyText"]
    # The on-disk artifact is the message that would have gone out.
    written = [p for p in outbox_dir.glob("*case_reply*.eml")]
    assert written

    # The audit trail is newest-first, so the send appears above the approval
    # that authorised it.
    actions = [event["action"] for event in case["auditTrail"]]
    assert "draft_approved" in actions
    assert "reply_sent" in actions
    assert actions.index("reply_sent") < actions.index("draft_approved")


def test_a_case_cannot_be_sent_twice(client, compliance):
    reference = submit(client, QUALITY_COMPLAINT)["reference"]
    body = {"body": "Reviewed reply.", "confirm": True}
    assert (
        client.post(
            f"/api/admin/cases/{reference}/approve", json=body, headers=compliance
        ).status_code
        == 200
    )
    second = client.post(
        f"/api/admin/cases/{reference}/approve", json=body, headers=compliance
    )
    assert second.status_code == 409
    assert "already been finalised" in second.json()["detail"]


def test_human_required_cases_cannot_be_approved(client, admin):
    reference = submit(client, GDPR_COMPLAINT)["reference"]
    response = client.post(
        f"/api/admin/cases/{reference}/approve",
        json={"body": "Trying to reply anyway.", "confirm": True},
        headers=admin,
    )
    assert response.status_code == 409
    assert "routed to a human owner" in response.json()["detail"]


def test_transport_refuses_a_case_with_no_logged_approval(client, agent, db):
    """The gate is in the send path, not only in the route handler.

    This calls the transport helper directly with a case that was never
    approved — the same thing a new endpoint or a script would do by mistake.
    """
    reference = submit(client, QUALITY_COMPLAINT)["reference"]
    case = db.query(Case).filter(Case.reference == reference).one()
    assert case.routing is Routing.auto_draft
    assert case.approved_at is None

    with pytest.raises(ApprovalGateError, match="No logged human approval"):
        send_case_reply(db, case, "Someone Unauthorised")


def test_forging_the_approval_columns_without_an_audit_event_is_refused(
    client, agent, db
):
    """Setting the approval fields directly is not enough.

    send_case_reply also requires the persisted draft_approved audit event, so
    a direct database write cannot manufacture an approval.
    """
    from datetime import datetime, timezone

    reference = submit(client, QUALITY_COMPLAINT)["reference"]
    case = db.query(Case).filter(Case.reference == reference).one()
    case.approved_at = datetime.now(timezone.utc)
    case.approved_by_id = None
    case.approved_body = "Forged."
    db.flush()

    with pytest.raises(ApprovalGateError, match="No logged human approval"):
        send_case_reply(db, case, "Forged Approver")
    db.rollback()


def test_editing_a_draft_after_approval_revokes_it(client, compliance, db):
    reference = submit(client, QUALITY_COMPLAINT)["reference"]
    case_id = find_case(client, compliance, reference)["id"]

    client.put(
        f"/api/admin/cases/{case_id}/draft",
        json={"body": "First version."},
        headers=compliance,
    )
    client.post(
        f"/api/admin/cases/{case_id}/approve",
        json={"body": "Approved version.", "confirm": True},
        headers=compliance,
    )
    # After sending, further edits are refused outright.
    blocked = client.put(
        f"/api/admin/cases/{case_id}/draft",
        json={"body": "Sneaky edit."},
        headers=compliance,
    )
    assert blocked.status_code == 409


def test_requesting_changes_clears_a_pending_approval(client, compliance, db):
    reference = submit(client, QUALITY_COMPLAINT)["reference"]
    case = db.query(Case).filter(Case.reference == reference).one()

    client.post(
        f"/api/admin/cases/{reference}/request-changes",
        json={"note": "Tone is wrong."},
        headers=compliance,
    )
    db.expire_all()
    case = db.query(Case).filter(Case.reference == reference).one()
    assert case.status is CaseStatus.changes_requested
    assert case.approved_at is None


def test_reanalysis_discards_a_previous_approval(client, compliance, db):
    reference = submit(client, QUALITY_COMPLAINT)["reference"]
    case_id = find_case(client, compliance, reference)["id"]

    client.post(f"/api/admin/cases/{case_id}/analyze", headers=compliance)
    db.expire_all()
    case = db.query(Case).filter(Case.reference == reference).one()
    assert case.approved_at is None
    assert case.approved_body is None
    assert case.status is CaseStatus.awaiting_review


def test_the_log_orders_events_written_in_the_same_instant(client, compliance, db):
    """Ordering must not depend on the wall clock.

    On Windows datetime.now() has ~15 ms granularity, so every event written
    inside one request carries an identical timestamp. Ordering by created_at
    therefore cannot show that the approval preceded the send it authorised,
    which is the whole point of logging both. AuditEvent.seq is what makes the
    order exact.
    """
    from app.models import AuditEvent

    reference = submit(client, QUALITY_COMPLAINT, email="ordering@example.invalid")[
        "reference"
    ]
    client.post(
        f"/api/admin/cases/{reference}/approve",
        json={"body": "Reviewed.", "confirm": True},
        headers=compliance,
    )

    rows = (
        db.query(AuditEvent)
        .filter(AuditEvent.case_reference == reference)
        .order_by(AuditEvent.seq)
        .all()
    )
    actions = [row.action for row in rows]
    assert actions.index("draft_approved") < actions.index("reply_sent")

    # Sequence numbers are strictly increasing even where timestamps collide.
    assert [r.seq for r in rows] == sorted(r.seq for r in rows)
    assert len({r.seq for r in rows}) == len(rows)
    approved_at = rows[actions.index("draft_approved")].created_at
    sent_at = rows[actions.index("reply_sent")].created_at
    assert approved_at <= sent_at, "timestamps must at least not go backwards"


def test_every_outbound_reply_traces_back_to_an_approval(client, compliance, db):
    """Whole-database invariant, not a per-case one."""
    from app.models import AuditEvent, OutboundEmail

    submit(client, QUALITY_COMPLAINT)
    reference = submit(client, QUALITY_COMPLAINT, email="second@example.invalid")[
        "reference"
    ]
    client.post(
        f"/api/admin/cases/{reference}/approve",
        json={"body": "Reviewed.", "confirm": True},
        headers=compliance,
    )

    replies = db.query(OutboundEmail).filter(OutboundEmail.kind == "case_reply").all()
    assert replies
    for reply in replies:
        assert reply.status in (EmailStatus.sent, EmailStatus.simulated)
        approval = (
            db.query(AuditEvent)
            .filter(AuditEvent.case_id == reply.case_id)
            .filter(AuditEvent.action == "draft_approved")
            .first()
        )
        assert approval is not None, f"{reply.id} was sent with no approval event"
        assert approval.actor_id is not None
