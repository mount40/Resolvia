"""The inbound email channel: complaints in, approvals in, replies out."""

from __future__ import annotations

from email.message import EmailMessage

import pytest
from conftest import QUALITY_COMPLAINT, find_case, submit

from app.config import settings
from app.models import Case, CaseStatus


def drop(maildrop_dir, *, sender: str, subject: str, body: str, name: str = "") -> None:
    message = EmailMessage()
    message["From"] = f"{name} <{sender}>" if name else sender
    message["To"] = settings.email_from
    message["Subject"] = subject
    message["Message-ID"] = f"<{abs(hash((sender, subject, body))):x}@test.invalid>"
    message.set_content(body)
    path = maildrop_dir / f"{abs(hash((sender, subject, body))):x}.eml"
    path.write_bytes(bytes(message))


@pytest.fixture(autouse=True)
def _reset_email_approvals():
    original = settings.allow_email_approvals
    yield
    settings.allow_email_approvals = original


# ---------------------------------------------------------------------------
# Complaints arriving by email
# ---------------------------------------------------------------------------


def test_an_emailed_complaint_becomes_a_triaged_case(client, admin, maildrop_dir):
    drop(
        maildrop_dir,
        sender="customer@example.invalid",
        name="Георги Иванов",
        subject="Натрошени таблетки в опаковката",
        body=QUALITY_COMPLAINT,
    )

    result = client.post("/api/admin/mail/poll", headers=admin).json()
    assert result["processed"] == 1
    assert result["complaints"] == 1
    assert result["rejected"] == 0

    inbox = client.get("/api/admin/mail/inbox", headers=admin).json()
    entry = next(e for e in inbox if e["fromAddress"] == "customer@example.invalid")
    assert entry["kind"] == "complaint"
    assert entry["status"] == "processed"
    assert entry["caseReference"]

    case = find_case(client, admin, entry["caseReference"])
    assert case["channel"] == "email"
    assert case["complainantName"] == "Георги Иванов"
    assert case["category"] == "product_quality"
    assert case["status"] == "awaiting_review"
    # The subject is kept with the body so nothing the customer wrote is lost.
    assert "Натрошени таблетки" in case["complaintText"]


def test_the_same_message_is_not_ingested_twice(client, admin, maildrop_dir):
    args = dict(
        sender="dupe@example.invalid", subject="Празно гнездо в блистера", body=QUALITY_COMPLAINT
    )
    drop(maildrop_dir, **args)
    first = client.post("/api/admin/mail/poll", headers=admin).json()
    assert first["complaints"] == 1

    drop(maildrop_dir, **args)  # identical Message-ID
    second = client.post("/api/admin/mail/poll", headers=admin).json()
    assert second["complaints"] == 0
    assert second["skipped"] == 1


def test_an_english_complaint_gets_an_english_reply_language(
    client, admin, maildrop_dir
):
    drop(
        maildrop_dir,
        sender="english@example.invalid",
        subject="Crumbled tablets",
        body=(
            "The tablets in the box I bought were crumbled and one blister pocket "
            "was empty. Batch number 2408153, expiry 08.2027. I kept the pack. "
            "Please check the batch for a defect."
        ),
    )
    client.post("/api/admin/mail/poll", headers=admin)
    inbox = client.get("/api/admin/mail/inbox", headers=admin).json()
    entry = next(e for e in inbox if e["fromAddress"] == "english@example.invalid")
    case = find_case(client, admin, entry["caseReference"])
    assert case["replyLanguage"] == "en"
    assert "Dear" in (case["customerDraft"] or "")


def test_the_maildrop_test_harness_writes_a_real_eml(client, admin, maildrop_dir):
    response = client.post(
        "/api/admin/mail/maildrop",
        json={
            "fromAddress": "harness@example.invalid",
            "fromName": "Harness",
            "subject": "Рекламация",
            "body": QUALITY_COMPLAINT,
        },
        headers=admin,
    )
    assert response.status_code == 201
    assert client.post("/api/admin/mail/poll", headers=admin).json()["complaints"] == 1


# ---------------------------------------------------------------------------
# Approvals arriving by email
# ---------------------------------------------------------------------------


def _pending_reference(client, headers) -> str:
    return submit(client, QUALITY_COMPLAINT, email="await@example.invalid")["reference"]


def test_email_approval_is_refused_while_the_feature_is_off(
    client, admin, maildrop_dir
):
    settings.allow_email_approvals = False
    reference = _pending_reference(client, admin)
    drop(
        maildrop_dir,
        sender="compliance@resolvia.invalid",
        subject=f"APPROVE {reference}",
        body="Approval-Token: s3cret-token\n",
    )

    result = client.post("/api/admin/mail/poll", headers=admin).json()
    assert result["rejected"] == 1
    assert any("disabled" in note for note in result["notes"])
    assert find_case(client, admin, reference)["status"] != "sent"


def test_email_approval_sends_the_stored_draft(client, admin, maildrop_dir):
    settings.allow_email_approvals = True
    reference = _pending_reference(client, admin)
    drop(
        maildrop_dir,
        sender="compliance@resolvia.invalid",
        subject=f"APPROVE {reference}",
        body="Approval-Token: s3cret-token\n",
    )

    result = client.post("/api/admin/mail/poll", headers=admin).json()
    assert result["approvals"] == 1, result

    case = find_case(client, admin, reference)
    assert case["status"] == "sent"
    assert case["approvalChannel"] == "email"
    # approvedBy names the person; the audit entry records how they approved.
    assert case["approvedBy"].startswith("Петър Илиев")
    approval = next(e for e in case["auditTrail"] if e["action"] == "draft_approved")
    assert "(by email)" in approval["actorLabel"]
    assert approval["detail"]["channel"] == "email"

    reply = next(e for e in case["emails"] if e["kind"] == "case_reply")
    # With no replacement supplied, the stored draft is what goes out.
    assert reply["bodyText"].startswith(case["customerDraft"].split("\n")[0])


def test_email_approval_can_replace_the_draft_body(client, admin, maildrop_dir):
    settings.allow_email_approvals = True
    reference = _pending_reference(client, admin)
    drop(
        maildrop_dir,
        sender="compliance@resolvia.invalid",
        subject=f"APPROVE {reference}",
        body=(
            "Approval-Token: s3cret-token\n\n"
            "--- REPLY BELOW ---\n"
            "Уважаеми господине, проверката на партидата приключи.\n"
        ),
    )
    client.post("/api/admin/mail/poll", headers=admin)

    case = find_case(client, admin, reference)
    assert case["status"] == "sent"
    reply = next(e for e in case["emails"] if e["kind"] == "case_reply")
    assert "проверката на партидата приключи" in reply["bodyText"]


def test_email_approval_needs_the_shared_secret(client, admin, maildrop_dir):
    settings.allow_email_approvals = True
    reference = _pending_reference(client, admin)
    drop(
        maildrop_dir,
        sender="compliance@resolvia.invalid",
        subject=f"APPROVE {reference}",
        body="Approval-Token: wrong-token\n",
    )

    result = client.post("/api/admin/mail/poll", headers=admin).json()
    assert result["rejected"] == 1
    assert any("Approval-Token" in note for note in result["notes"])
    assert find_case(client, admin, reference)["status"] != "sent"


def test_email_approval_needs_an_allowlisted_sender(client, admin, maildrop_dir):
    settings.allow_email_approvals = True
    reference = _pending_reference(client, admin)
    drop(
        maildrop_dir,
        sender="attacker@example.invalid",
        subject=f"APPROVE {reference}",
        body="Approval-Token: s3cret-token\n",
    )

    result = client.post("/api/admin/mail/poll", headers=admin).json()
    assert result["rejected"] == 1
    assert any("allowlist" in note.lower() for note in result["notes"])
    assert find_case(client, admin, reference)["status"] != "sent"


def test_email_approval_still_respects_the_role_check(client, admin, maildrop_dir, db):
    """An allowlisted address with the wrong role cannot approve either."""
    settings.allow_email_approvals = True
    original = settings.approval_email_allowlist
    settings.approval_email_allowlist = "agent@resolvia.invalid"
    try:
        reference = _pending_reference(client, admin)
        drop(
            maildrop_dir,
            sender="agent@resolvia.invalid",
            subject=f"APPROVE {reference}",
            body="Approval-Token: s3cret-token\n",
        )
        result = client.post("/api/admin/mail/poll", headers=admin).json()
        assert result["rejected"] == 1
        assert any("cannot approve" in note for note in result["notes"])
    finally:
        settings.approval_email_allowlist = original


def test_email_rejection_moves_the_case_to_changes_requested(
    client, admin, maildrop_dir, db
):
    settings.allow_email_approvals = True
    reference = _pending_reference(client, admin)
    drop(
        maildrop_dir,
        sender="compliance@resolvia.invalid",
        subject=f"REJECT {reference}",
        body=(
            "Approval-Token: s3cret-token\n\n"
            "--- REPLY BELOW ---\n"
            "Формулировката обещава конкретен изход. Преработете.\n"
        ),
    )
    client.post("/api/admin/mail/poll", headers=admin)

    db.expire_all()
    case = db.query(Case).filter(Case.reference == reference).one()
    assert case.status is CaseStatus.changes_requested
    assert case.approved_at is None


def test_an_unparseable_reference_is_parked_not_crashed(client, admin, maildrop_dir):
    settings.allow_email_approvals = True
    drop(
        maildrop_dir,
        sender="compliance@resolvia.invalid",
        subject="APPROVE BG-SPH-2099-9999",
        body="Approval-Token: s3cret-token\n",
    )
    result = client.post("/api/admin/mail/poll", headers=admin).json()
    assert result["rejected"] == 1
    assert any("No case with reference" in note for note in result["notes"])


def test_approval_template_never_discloses_the_secret(client, compliance):
    reference = submit(client, QUALITY_COMPLAINT)["reference"]
    template = client.get(
        "/api/admin/mail/approval-template",
        params={"reference": reference},
        headers=compliance,
    ).json()
    assert template["subject"] == f"APPROVE {reference}"
    assert settings.approval_email_secret not in template["body"]
    assert "caveat" in template
