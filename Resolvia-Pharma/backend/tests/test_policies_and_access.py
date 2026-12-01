"""Policy library, role separation, audit trail and the loopback guard."""

from __future__ import annotations

from conftest import QUALITY_COMPLAINT, GDPR_COMPLAINT, submit

from app.config import Settings


# ---------------------------------------------------------------------------
# Policy library
# ---------------------------------------------------------------------------


def test_the_library_is_seeded_with_the_six_default_clauses(client, agent):
    policies = client.get("/api/admin/policies", headers=agent).json()
    assert len(policies) >= 6
    titles = {p["title"] for p in policies}
    assert "Рекламации за качество на лекарствени продукти" in titles
    assert "Съобщаване на нежелани лекарствени реакции" in titles


def test_only_compliance_and_admin_can_edit_the_library(client, agent, compliance):
    payload = {"title": "Нова клауза за тест", "text": "Текст на клаузата за тест."}
    assert (
        client.post("/api/admin/policies", json=payload, headers=agent).status_code
        == 403
    )
    created = client.post("/api/admin/policies", json=payload, headers=compliance)
    assert created.status_code == 201
    assert created.json()["version"] == 1


def test_edits_are_versioned_and_attributed(client, compliance):
    created = client.post(
        "/api/admin/policies",
        json={"title": "Клауза с версии", "text": "Първоначален текст на клаузата."},
        headers=compliance,
    ).json()

    updated = client.put(
        f"/api/admin/policies/{created['id']}",
        json={"text": "Редактиран текст на клаузата.", "changeNote": "Уточнение."},
        headers=compliance,
    ).json()

    assert updated["version"] == 2
    assert updated["updatedBy"].startswith("Петър Илиев")

    revisions = client.get(
        f"/api/admin/policies/{created['id']}/revisions", headers=compliance
    ).json()
    assert [r["version"] for r in revisions] == [2, 1]
    assert revisions[0]["changeNote"] == "Уточнение."


def test_a_retired_clause_stops_being_offered_to_the_analyzer(client, compliance):
    created = client.post(
        "/api/admin/policies",
        json={
            "title": "Клауза за оттегляне",
            "text": "Тази клауза ще бъде оттеглена след теста.",
        },
        headers=compliance,
    ).json()

    client.delete(f"/api/admin/policies/{created['id']}", headers=compliance)
    active = client.get("/api/admin/policies", headers=compliance).json()
    assert created["id"] not in {p["id"] for p in active}

    # Still readable, so an old citation can be traced.
    archived = client.get(
        "/api/admin/policies", params={"include_inactive": True}, headers=compliance
    ).json()
    assert created["id"] in {p["id"] for p in archived}


def test_uploaded_files_must_be_txt_or_md(client, compliance):
    rejected = client.post(
        "/api/admin/policies/upload",
        files={"file": ("policy.pdf", b"%PDF-1.4", "application/pdf")},
        headers=compliance,
    )
    assert rejected.status_code == 415

    accepted = client.post(
        "/api/admin/policies/upload",
        files={
            "file": (
                "Правила за рекламации на дистрибутори.md",
                "# Правила\n\nТекст на правилото за рекламации.".encode(),
                "text/markdown",
            )
        },
        headers=compliance,
    )
    assert accepted.status_code == 201
    # The title defaults to the filename without its extension.
    assert accepted.json()["title"] == "Правила за рекламации на дистрибутори"


def test_an_empty_library_yields_an_explicit_no_match(client, compliance, db):
    """The analyzer must say so, not invent a citation."""
    from app.services.analyzer import (
        AnalysisRequest,
        get_analyzer,
        validate_result,
    )
    from app.services.analyzer.base import NO_POLICY_MATCH

    result = validate_result(
        get_analyzer().analyze(
            AnalysisRequest(complaint_text=QUALITY_COMPLAINT, language="bg", policies=[])
        ),
        [],
    )
    assert result.cited_policy_title == NO_POLICY_MATCH
    assert result.cited_policy_excerpt == ""


def test_a_fabricated_citation_is_downgraded_not_shown(client):
    from app.services.analyzer import PolicyDoc, validate_result
    from app.services.analyzer.base import NO_POLICY_MATCH, AnalysisResult

    library = [PolicyDoc(id="p1", title="Real clause", text="The real clause text.")]
    forged = AnalysisResult(
        category="product_quality",
        severity="low",
        regulatory_flags=[],
        routing="auto_draft",
        cited_policy_title="A clause that does not exist",
        cited_policy_excerpt="Something the model made up.",
        internal_summary="x",
        customer_draft="Dear Sir or Madam,",
        handoff_note=None,
        confidence=0.9,
    )
    checked = validate_result(forged, library)
    assert checked.cited_policy_title == NO_POLICY_MATCH
    assert checked.cited_policy_excerpt == ""
    assert checked.confidence <= 0.4


# ---------------------------------------------------------------------------
# Access control
# ---------------------------------------------------------------------------


def test_admin_endpoints_reject_anonymous_callers(client):
    for path in (
        "/api/admin/cases",
        "/api/admin/policies",
        "/api/admin/audit",
        "/api/admin/mail/outbox",
    ):
        assert client.get(path).status_code == 401


def test_bad_credentials_are_rejected(client):
    response = client.post(
        "/api/auth/login",
        json={"email": "agent@resolvia.invalid", "password": "wrong"},
        headers={},
    )
    assert response.status_code == 401


def test_data_protection_cases_are_visible_only_to_the_dpo(client, agent, dpo):
    reference = submit(client, GDPR_COMPLAINT, email="gdpr@example.invalid")[
        "reference"
    ]

    blocked = client.get(f"/api/admin/cases/{reference}", headers=agent)
    assert blocked.status_code == 403
    assert "Data Protection Officer" in blocked.json()["detail"]

    assert client.get(f"/api/admin/cases/{reference}", headers=dpo).status_code == 200

    # They are filtered out of the queue too, not just the detail view.
    queue = client.get("/api/admin/cases", headers=agent).json()
    assert reference not in {c["reference"] for c in queue}
    dpo_queue = client.get("/api/admin/cases", headers=dpo).json()
    assert reference in {c["reference"] for c in dpo_queue}


def test_restricted_cases_are_excluded_before_paging(client, agent):
    """The filter has to be a SQL predicate, not a pass over the page.

    The data-protection case below is the newest, so it lands first in the
    default ordering. Filtering after LIMIT would hand the agent an empty page.
    """
    submit(client, QUALITY_COMPLAINT, email="page-fee@example.invalid")
    submit(client, GDPR_COMPLAINT, email="page-gdpr@example.invalid")

    page = client.get("/api/admin/cases", params={"limit": 1}, headers=agent).json()
    assert len(page) == 1, "the restricted case consumed the page slot"
    assert page[0]["category"] != "data_protection"


def test_dashboard_counts_are_scoped_to_what_the_role_can_see(client, agent, dpo):
    submit(client, GDPR_COMPLAINT, email="stats-gdpr@example.invalid")

    agent_stats = client.get("/api/admin/cases/stats", headers=agent).json()
    dpo_stats = client.get("/api/admin/cases/stats", headers=dpo).json()

    assert (
        dpo_stats["counts"]["routed_compliance"]
        > agent_stats["counts"]["routed_compliance"]
    ), "agent tile counts must not include data-protection cases"
    assert dpo_stats["counts"]["total"] > agent_stats["counts"]["total"]


def test_the_session_reports_the_permissions_the_ui_relies_on(client, agent):
    session = client.get("/api/auth/session", headers=agent).json()
    assert session["user"]["role"] == "agent"
    assert "case.approve_send" not in session["permissions"]
    assert "case.view" in session["permissions"]


# ---------------------------------------------------------------------------
# Audit trail
# ---------------------------------------------------------------------------


def test_the_audit_trail_survives_a_restart(client, compliance, db):
    """It is a table, not the in-memory log the concept demo had."""
    from app.models import AuditEvent

    reference = submit(client, QUALITY_COMPLAINT, email="audit@example.invalid")[
        "reference"
    ]
    client.post(
        f"/api/admin/cases/{reference}/approve",
        json={"body": "Reviewed.", "confirm": True},
        headers=compliance,
    )

    db.expire_all()
    rows = (
        db.query(AuditEvent)
        .filter(AuditEvent.case_reference == reference)
        .order_by(AuditEvent.created_at)
        .all()
    )
    actions = [row.action for row in rows]
    for expected in (
        "case_created",
        "acknowledgement_sent",
        "analysis_completed",
        "draft_approved",
        "reply_sent",
    ):
        assert expected in actions, actions


def test_the_audit_endpoint_filters_by_case(client, compliance):
    reference = submit(client, QUALITY_COMPLAINT, email="filter@example.invalid")[
        "reference"
    ]
    events = client.get(
        "/api/admin/audit",
        params={"case_reference": reference},
        headers=compliance,
    ).json()
    assert events
    assert {e["caseReference"] for e in events} == {reference}


# ---------------------------------------------------------------------------
# Deployment guards
# ---------------------------------------------------------------------------


def shipped_defaults() -> Settings:
    """Settings as shipped, ignoring any local .env.

    These tests assert that the defaults in config.py are safe. Reading a
    developer's .env here would let a local override mask a regression in the
    values everyone else gets.
    """
    return Settings(_env_file=None)


def test_loopback_is_the_default_and_public_binds_are_flagged():
    assert shipped_defaults().host == "127.0.0.1"
    assert shipped_defaults().binds_publicly() is False
    assert shipped_defaults().allow_public_bind is False

    assert Settings(host="0.0.0.0").binds_publicly() is True
    assert Settings(host="192.168.1.20").binds_publicly() is True
    assert Settings(host="::1").binds_publicly() is False
    # An unresolvable hostname is treated as public rather than assumed safe.
    assert Settings(host="resolvia.example.com").binds_publicly() is True


def test_the_defaults_send_no_real_email_and_call_no_api():
    defaults = shipped_defaults()
    assert defaults.analyzer == "local_rules"
    assert defaults.email_outbound_backend == "filesystem"
    assert defaults.email_inbound_backend == "maildrop"
    assert defaults.inbound_poll_enabled is False
    assert defaults.allow_email_approvals is False
    assert defaults.anthropic_api_key == ""
    assert defaults.smtp_host == ""
    assert defaults.imap_host == ""


def test_health_reports_the_analyzer_and_binding(client):
    body = client.get("/api/health").json()
    assert body["ok"] is True
    assert body["analyzer"]["engine"] == "local_rules"
    assert body["analyzer"]["network"] is False
    assert body["public"] is False


def test_an_empty_address_override_never_becomes_a_malformed_header():
    """RESOLVIA_EMAIL_FROM= is the empty string, not "unset".

    A half-filled .env used to render "Demo Pharma Complaints Team <>" into the
    From header of every outbound message.
    """
    blank = Settings(_env_file=None, email_from="", email_reply_to="   ")
    assert blank.email_from == "complaints@resolvia.invalid"
    assert blank.email_reply_to == "complaints@resolvia.invalid"

    explicit = Settings(_env_file=None, email_from="ops@example.invalid")
    assert explicit.email_from == "ops@example.invalid"


def test_no_demo_disclaimer_is_appended_to_customer_email(client, compliance):
    reference = submit(client, QUALITY_COMPLAINT, email="clean@example.invalid")[
        "reference"
    ]
    client.post(
        f"/api/admin/cases/{reference}/approve",
        json={"body": "Уважаеми господине,\n\nРазглеждаме случая.", "confirm": True},
        headers=compliance,
    )
    case = client.get(f"/api/admin/cases/{reference}", headers=compliance).json()

    assert case["emails"]
    for email in case["emails"]:
        lowered = email["bodyText"].lower()
        for phrase in ("concept demo", "not a demo pharma product", "демонстрационен"):
            assert phrase not in lowered, f"{phrase!r} leaked into {email['kind']}"


def test_the_suite_is_insulated_from_a_local_env_file():
    """A developer's .env must not change what the tests exercise.

    A local RESOLVIA_ACCESS_PASSWORD once turned the gate on for every test in
    the suite, which failed 58 of them for reasons that had nothing to do with
    the code under test. conftest pins the settings the suite depends on.
    """
    from app.config import settings

    assert settings.access_password == "", (
        "the access gate must be off in tests regardless of the local .env"
    )
    assert settings.anthropic_api_key == "", "tests must never call a real API"
    assert settings.email_outbound_backend == "filesystem"
    assert settings.binds_publicly() is False
