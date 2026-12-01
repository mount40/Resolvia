"""Public intake, classification and the SLA computation."""

from __future__ import annotations

import re
from datetime import date

from conftest import (
    DEMO_PASSWORD,
    QUALITY_COMPLAINT,
    ADVERSE_EVENT_COMPLAINT,
    GDPR_COMPLAINT,
    find_case,
    submit,
)

SHORTAGE_COMPLAINT = (
    "От месец не мога да намеря Тебокан 120 mg в нито една аптека в Пловдив. "
    "Навсякъде ми казват, че няма доставка и не знаят кога ще има."
)

REFERENCE_RE = re.compile(r"^BG-SPH-\d{4}-\d{4}$")


def test_public_submission_creates_a_case_and_acknowledges(client, outbox_dir, agent):
    receipt = submit(client, QUALITY_COMPLAINT)

    assert REFERENCE_RE.match(receipt["reference"]), receipt["reference"]
    assert receipt["acknowledgementSent"] is True

    case = find_case(client, agent, receipt["reference"])
    assert case["complainantEmail"] == "ivan@example.invalid"
    assert case["channel"] == "web_form"
    assert case["category"] == "product_quality"
    assert case["status"] == "awaiting_review"

    kinds = [email["kind"] for email in case["emails"]]
    assert kinds == ["acknowledgement"]
    ack = case["emails"][0]
    assert ack["status"] == "simulated"
    assert ack["toAddress"] == "ivan@example.invalid"
    assert receipt["reference"] in ack["bodyText"]
    assert list(outbox_dir.glob("*.eml")), "no .eml written to the outbox"


def test_email_is_required_and_must_be_valid(client):
    for payload in (
        {"fullName": "X", "complaint": QUALITY_COMPLAINT, "language": "bg", "consent": True},
        {
            "email": "not-an-address",
            "complaint": QUALITY_COMPLAINT,
            "language": "bg",
            "consent": True,
        },
    ):
        assert client.post("/api/public/complaints", json=payload).status_code == 422


def test_consent_is_required(client):
    response = client.post(
        "/api/public/complaints",
        json={
            "email": "ivan@example.invalid",
            "complaint": QUALITY_COMPLAINT,
            "language": "bg",
            "consent": False,
        },
    )
    assert response.status_code == 422


def test_sla_uses_the_pharmacovigilance_day_zero_clock_and_reporting_ceiling(
    client, agent
):
    receipt = submit(client, ADVERSE_EVENT_COMPLAINT)
    case = find_case(client, agent, receipt["reference"])

    assert case["category"] == "adverse_reaction"
    # The internal handover to Pharmacovigilance: one calendar day from day 0.
    assert case["sla"]["deadlineDays"] == 1
    assert case["sla"]["dayBasis"] == "calendar"
    assert case["sla"]["escalationBody"].startswith("Изпълнителна агенция")
    # The regulatory reporting ceiling only applies to the pharmacovigilance
    # family, and counts calendar days from the same day 0.
    assert case["sla"]["secondaryCeilingDate"] is not None
    assert "15" in case["sla"]["secondaryNote"]
    deadline = date.fromisoformat(case["sla"]["deadlineDate"])
    ceiling = date.fromisoformat(case["sla"]["secondaryCeilingDate"])
    assert (ceiling - deadline).days == 14
    # A one-day clock is critical from the moment the case arrives.
    assert case["sla"]["urgency"] == "critical"


def test_general_complaints_get_the_thirty_day_kzp_deadline(client, agent):
    case = find_case(client, agent, submit(client, SHORTAGE_COMPLAINT)["reference"])
    assert case["category"] == "availability_supply"
    assert case["sla"]["deadlineDays"] == 30
    assert "КЗП" in case["sla"]["escalationBody"]
    assert case["sla"]["secondaryCeilingDate"] is None


def test_quality_complaints_go_to_the_drug_agency_not_kzp(client, agent):
    case = find_case(client, agent, submit(client, QUALITY_COMPLAINT)["reference"])
    assert case["category"] == "product_quality"
    assert case["sla"]["deadlineDays"] == 30
    assert "ИАЛ" in case["sla"]["escalationBody"]
    assert case["sla"]["secondaryCeilingDate"] is None


def test_a_child_swallowing_a_product_runs_on_the_pharmacovigilance_clock(
    client, agent
):
    """Accidental ingestion is a special situation: reportable, and on day 0.

    This once came out as category "other" with a 30-day KZP deadline, flagged
    and routed correctly but on the wrong clock.
    """
    text = (
        "Детето ми глътна по погрешка две таблетки от вашия сироп за кашлица, "
        "повърна веднъж. Сега е добре. Какво да правим?"
    )
    case = find_case(client, agent, submit(client, text)["reference"])

    assert case["category"] == "adverse_reaction"
    assert "adverse_event" in case["regulatoryFlags"]
    assert case["routing"] == "human_required"
    assert case["sla"]["deadlineDays"] == 1


def test_data_protection_is_forced_to_a_human_with_no_draft(client, dpo):
    case = find_case(client, dpo, submit(client, GDPR_COMPLAINT)["reference"])

    assert case["category"] == "data_protection"
    assert case["routing"] == "human_required"
    assert case["status"] == "routed_compliance"
    assert case["customerDraft"] is None
    assert case["handoffNote"]
    assert "data_protection" in case["regulatoryFlags"]
    # Data-protection cases never carry a consumer-body escalation.
    assert case["sla"]["customerEscalatable"] is False
    assert case["sla"]["deadlineDays"] == 30


def test_an_adverse_event_is_forced_to_a_human_with_no_draft(client, agent):
    case = find_case(client, agent, submit(client, ADVERSE_EVENT_COMPLAINT)["reference"])

    assert case["category"] == "adverse_reaction"
    assert case["routing"] == "human_required"
    assert case["customerDraft"] is None
    assert "adverse_event" in case["regulatoryFlags"]
    assert case["severity"] == "high"


def test_citations_are_verbatim_from_the_policy_library(client, agent):
    case = find_case(client, agent, submit(client, QUALITY_COMPLAINT)["reference"])

    policies = client.get("/api/admin/policies", headers=agent).json()
    match = next(p for p in policies if p["title"] == case["citedPolicyTitle"])

    excerpt = case["citedPolicyExcerpt"].rstrip("…").strip()
    assert excerpt, "a matched policy must carry an excerpt"
    assert len(excerpt.split()) <= 25
    assert excerpt in " ".join(match["text"].split())


def test_public_status_lookup_needs_the_matching_email_and_leaks_nothing(client):
    receipt = submit(client, QUALITY_COMPLAINT, email="lookup@example.invalid")
    reference = receipt["reference"]

    wrong = client.get(
        f"/api/public/complaints/{reference}", params={"email": "someone@else.invalid"}
    )
    assert wrong.status_code == 404

    ok = client.get(
        f"/api/public/complaints/{reference}", params={"email": "lookup@example.invalid"}
    )
    assert ok.status_code == 200
    body = ok.json()
    assert set(body) == {
        "reference",
        "status",
        "receivedAt",
        "deadlineDate",
        "replySentAt",
    }


def test_a_complaint_matching_no_keyword_survives_intake(client, agent):
    """The "other" category has no lexicon of its own.

    Looking up its cues used to raise KeyError, which escaped the analyzer's
    error handling and surfaced as a 500 on the public form, stranding the case
    in "analyzing". Off-topic text is the likeliest real-world input, so it has
    to land as an ordinary case for a human.
    """
    receipt = submit(
        client,
        "Чаках 40 минути на телефонната ви линия в петък следобед и никой не "
        "вдигна. Това е неприемливо обслужване и исках да го знаете.",
        email="offtopic@example.invalid",
    )
    case = find_case(client, agent, receipt["reference"])

    assert case["category"] == "other"
    assert case["status"] != "analyzing"
    assert case["analysisErrorCode"] is None
    # No lexicon, no grounding, low confidence: it must go to a human.
    assert case["routing"] == "human_required"
    assert case["customerDraft"] is None
    assert case["citedPolicyTitle"] == "No matching policy on file"
    # The general-complaints deadline still applies.
    assert case["sla"]["deadlineDays"] == 30


def test_an_analyzer_fault_is_recorded_not_raised(client, agent, monkeypatch):
    """Any unexpected analyzer exception becomes a failed analysis, not a 500."""
    from app.services import cases as case_service

    class Exploding:
        name = "exploding"

        def analyze(self, request):
            raise RuntimeError("boom")

    monkeypatch.setattr(case_service, "get_analyzer", lambda: Exploding())

    receipt = submit(client, QUALITY_COMPLAINT, email="fault@example.invalid")
    case = find_case(client, agent, receipt["reference"])

    assert case["status"] == "analysis_failed"
    assert case["analysisErrorCode"] == "unknown"
    assert "RuntimeError" not in (case["analysisErrorMessage"] or ""), (
        "the reviewer sees a plain-language message, not the exception text"
    )
    # The complaint itself is still there for a human to pick up.
    assert case["complaintText"]


def test_samples_are_served_for_the_picker(client):
    samples = client.get("/api/public/samples").json()
    assert len(samples) == 7
    assert {s["categoryHint"] for s in samples} == {
        "product_quality",
        "packaging_labelling",
        "availability_supply",
        "order_delivery",
        "adverse_reaction",
        "falsified_product",
        "data_protection",
    }


# ---------------------------------------------------------------------------
# The handling plan
# ---------------------------------------------------------------------------


def test_every_case_carries_a_handling_plan(client, agent):
    """Including drafted ones: it is the reviewer's pre-approval work."""
    case = find_case(client, agent, submit(client, QUALITY_COMPLAINT)["reference"])
    assert case["routing"] == "auto_draft"

    plan = case["handlingPlan"]
    assert len(plan) >= 2
    for step in plan:
        # A step without a reason is a bullet, not guidance.
        assert step["title"].strip()
        assert step["detail"].strip()
        assert isinstance(step["checklist"], list)


def test_a_case_routed_to_a_human_still_gets_a_plan(client, dpo):
    case = find_case(client, dpo, submit(client, GDPR_COMPLAINT)["reference"])
    assert case["routing"] == "human_required"
    assert case["customerDraft"] is None

    joined = " ".join(s["title"] + " " + s["detail"] for s in case["handlingPlan"])
    assert "ДЛЗД" in joined or "DPO" in joined


def test_an_unclassifiable_complaint_still_gets_a_plan(client, agent):
    receipt = submit(
        client,
        "Чаках 40 минути на телефонната ви линия в петък следобед и никой не "
        "вдигна. Това е неприемливо обслужване и исках да го знаете.",
        email="guidance@example.invalid",
    )
    case = find_case(client, agent, receipt["reference"])

    assert case["category"] == "other"
    assert case["handlingPlan"], "an unclassifiable case must not arrive empty"
    joined = " ".join(s["title"] + " " + s["detail"] for s in case["handlingPlan"])
    assert "библиотеката" in joined or "library" in joined


def test_the_fallback_declares_that_its_plan_is_generic(client, agent):
    """It cannot read the case, so it must not look like it did."""
    case = find_case(client, agent, submit(client, QUALITY_COMPLAINT)["reference"])
    first = case["handlingPlan"][0]
    assert "типов" in first["title"] or "generic" in first["title"]
    assert "ключови думи" in first["detail"] or "keywords" in first["detail"]


def test_a_suggested_reply_can_never_be_approved_and_sent(client, compliance, db):
    """It is stored apart from customer_draft on purpose.

    A starting point offered for a human-only case must not become sendable
    just because it exists, so the gate reads customer_draft and approved_body
    and never suggested_reply.
    """
    from app.models import Case

    # An adverse-event case, not a data-protection one: both are
    # human_required, but a data-protection case is DPO-only, so compliance
    # would be refused at the access check and never reach the approval gate
    # this test is about.
    reference = submit(client, ADVERSE_EVENT_COMPLAINT, email="starter@example.invalid")[
        "reference"
    ]
    case = db.query(Case).filter(Case.reference == reference).one()
    case.suggested_reply = "Здравейте, разглеждаме случая Ви."
    db.commit()

    blocked = client.post(
        f"/api/admin/cases/{reference}/approve",
        json={"body": "Здравейте, разглеждаме случая Ви.", "confirm": True},
        headers=compliance,
    )
    assert blocked.status_code == 409
    assert "routed to a human owner" in blocked.json()["detail"]


def test_the_plan_is_internal_and_never_reaches_the_customer(client, compliance):
    reference = submit(client, QUALITY_COMPLAINT, email="internal@example.invalid")[
        "reference"
    ]
    case = find_case(client, compliance, reference)
    assert case["handlingPlan"]

    approved = client.post(
        f"/api/admin/cases/{reference}/approve",
        json={"body": "Уважаеми господине,\n\nРазглеждаме случая.", "confirm": True},
        headers=compliance,
    ).json()

    for email in approved["emails"]:
        for step in case["handlingPlan"]:
            assert step["title"] not in email["bodyText"]
            assert step["detail"] not in email["bodyText"]

    public = client.get(
        f"/api/public/complaints/{reference}",
        params={"email": "internal@example.invalid"},
    ).json()
    assert "handlingPlan" not in public
    assert "suggestedReply" not in public


def test_malformed_plan_steps_are_dropped_and_the_rest_capped():
    from app.services.analyzer.base import MAX_PLAN_STEPS, _clean_plan

    assert _clean_plan(None) == []
    # Anything without both a title and a reason is discarded.
    assert _clean_plan([{"title": "t"}, {"detail": "d"}, "junk", 7]) == []

    cleaned = _clean_plan(
        [{"title": "  Keep the pack  ", "detail": "Discarded within days.",
          "checklist": ["log", "", None, "sign"]}]
    )
    assert cleaned == [
        {"title": "Keep the pack", "detail": "Discarded within days.",
         "checklist": ["log", "sign"]}
    ]

    many = [{"title": f"t{i}", "detail": "d"} for i in range(20)]
    assert len(_clean_plan(many)) == MAX_PLAN_STEPS


# ---------------------------------------------------------------------------
# Intake does not wait for the model
# ---------------------------------------------------------------------------


def test_the_receipt_is_returned_before_the_analysis_runs(client):
    """The customer must not wait on a model call that takes tens of seconds.

    The receipt is built from the case as it stands when the response is sent,
    so a status of "received" here is the proof: analysis had not run yet.
    """
    receipt = submit(client, QUALITY_COMPLAINT, email="fast@example.invalid")
    assert receipt["status"] == "received"
    # Nothing the customer sees depends on the analysis.
    assert receipt["reference"]
    assert receipt["acknowledgementSent"] is True


def test_the_analysis_still_happens_afterwards(client, agent):
    """Backgrounded, not skipped."""
    reference = submit(client, QUALITY_COMPLAINT, email="after@example.invalid")[
        "reference"
    ]
    case = find_case(client, agent, reference)
    assert case["status"] == "awaiting_review"
    assert case["category"] == "product_quality"
    assert case["customerDraft"]


def test_a_slow_model_does_not_delay_the_customer(client, monkeypatch):
    """A deliberately slow analyzer must not show up in the intake path."""
    import time

    from app.services import cases as case_service

    class Slow:
        name = "slow"

        def analyze(self, request):
            time.sleep(1.5)
            raise RuntimeError("never reached in this assertion")

    monkeypatch.setattr(case_service, "get_analyzer", lambda: Slow())

    started = time.monotonic()
    response = client.post(
        "/api/public/complaints",
        json={
            "email": "slow@example.invalid",
            "complaint": QUALITY_COMPLAINT,
            "language": "bg",
            "consent": True,
        },
    )
    elapsed = time.monotonic() - started

    assert response.status_code == 201
    assert response.json()["status"] == "received"
    # The test client drains background tasks before returning, so the wall
    # clock includes the sleep. What matters is that the *receipt* was built
    # before it: a synchronous analyze would have produced "awaiting_review"
    # or "analysis_failed" instead.
    assert elapsed >= 1.5


def test_the_detached_analysis_opens_its_own_session(client, db):
    """It runs after the request session is closed, so it cannot borrow it."""
    from app.models import Case
    from app.services.cases import analyze_case_detached

    reference = submit(client, QUALITY_COMPLAINT, email="detached@example.invalid")[
        "reference"
    ]
    case = db.query(Case).filter(Case.reference == reference).one()

    analyze_case_detached(case.id, reason="manual")
    db.expire_all()

    refreshed = db.query(Case).filter(Case.reference == reference).one()
    assert refreshed.analyzed_at is not None


def test_a_case_stranded_by_a_restart_is_requeued(client, db):
    """A process that dies mid-analysis must not leave a case stuck."""
    from app.models import AuditEvent, Case, CaseStatus
    from app.services.cases import requeue_stranded_analyses

    reference = submit(client, QUALITY_COMPLAINT, email="stranded@example.invalid")[
        "reference"
    ]
    case = db.query(Case).filter(Case.reference == reference).one()
    case.status = CaseStatus.analyzing
    db.commit()

    assert requeue_stranded_analyses(db) >= 1
    db.commit()
    db.expire_all()

    refreshed = db.query(Case).filter(Case.reference == reference).one()
    assert refreshed.status is CaseStatus.received, "still stuck in analyzing"

    logged = (
        db.query(AuditEvent)
        .filter(AuditEvent.case_reference == reference)
        .filter(AuditEvent.action == "analysis_requeued")
        .first()
    )
    assert logged is not None, "requeueing must be visible in the audit trail"


def test_no_write_lock_is_held_while_the_model_is_working(client, monkeypatch):
    """Signing in must not block behind an analysis.

    The case was marked "analyzing" and flushed before the model call, which in
    SQLite takes a write lock held until commit — so every other writer,
    sign-in included, blocked for the tens of seconds the call took and then
    failed with "database is locked". The analysis now commits before the slow
    part and again after it.

    The probe below runs *inside* the analyzer: if a write transaction were
    still open, this second connection could not commit.
    """
    from app.db import session_scope
    from app.models import AuditEvent, Case, CaseStatus
    from app.services import cases as case_service
    from app.services.analyzer.base import AnalysisResult

    observed = {}

    class Probing:
        name = "probing"

        def analyze(self, request):
            # A second connection writes, exactly as signing in would.
            with session_scope() as other:
                other.add(
                    AuditEvent(
                        action="lock_probe",
                        actor_label="probe",
                        detail={"ref": request.case_reference},
                    )
                )
            # And reads the case, to confirm "analyzing" was committed, not
            # sitting unflushed inside an open transaction.
            with session_scope() as other:
                row = (
                    other.query(Case)
                    .filter(Case.reference == request.case_reference)
                    .one()
                )
                observed["status"] = row.status

            return AnalysisResult(
                category="product_quality",
                severity="low",
                regulatory_flags=[],
                routing="human_required",
                cited_policy_title="No matching policy on file",
                cited_policy_excerpt="",
                internal_summary="probe",
                customer_draft=None,
                handoff_note="probe",
                handling_plan=[{"title": "t", "detail": "d", "checklist": []}],
                confidence=0.5,
            )

    monkeypatch.setattr(case_service, "get_analyzer", lambda: Probing())

    reference = submit(client, QUALITY_COMPLAINT, email="lock@example.invalid")[
        "reference"
    ]

    # The probe committed from another connection, so no lock was held.
    with session_scope() as db:
        probes = (
            db.query(AuditEvent).filter(AuditEvent.action == "lock_probe").count()
        )
    assert probes >= 1, "the second connection could not write — lock still held"
    assert observed["status"] is CaseStatus.analyzing, (
        "the analyzing status was not committed before the model call"
    )


def test_signing_in_works_while_an_analysis_is_running(client, monkeypatch):
    """The exact symptom: submit, then immediately sign in."""
    from app.services import cases as case_service
    from app.services.analyzer.base import AnalysisResult

    class SlowButPolite:
        name = "slow"

        def analyze(self, request):
            # Sign in from the middle of the analysis. This is the write that
            # used to fail with "database is locked".
            response = client.post(
                "/api/auth/login",
                json={
                    "email": "compliance@resolvia.invalid",
                    "password": DEMO_PASSWORD,
                },
            )
            assert response.status_code == 200, response.text
            return AnalysisResult(
                category="product_quality",
                severity="low",
                regulatory_flags=[],
                routing="human_required",
                cited_policy_title="No matching policy on file",
                cited_policy_excerpt="",
                internal_summary="x",
                customer_draft=None,
                handoff_note="x",
                handling_plan=[{"title": "t", "detail": "d", "checklist": []}],
                confidence=0.5,
            )

    monkeypatch.setattr(case_service, "get_analyzer", lambda: SlowButPolite())
    submit(client, QUALITY_COMPLAINT, email="concurrent@example.invalid")
