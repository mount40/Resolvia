"""The site-wide access gate.

A mistake here means the app is open to anyone who finds the hostname, so the
tests check what is *reachable* rather than what the code intends.
"""

from __future__ import annotations

import time

import pytest
from conftest import QUALITY_COMPLAINT, sign_in

from app import gate
from app.config import settings

PASSPHRASE = "correct-horse-battery-staple"

#: One route per surface the app exposes. All of them must be shut.
EVERY_SURFACE = [
    "/",
    "/status",
    "/admin",
    "/assets/index.js",
    "/api/health",
    "/api/public/samples",
    "/api/public/rules",
    "/api/admin/cases",
    "/api/auth/session",
    "/docs",
    "/openapi.json",
]


@pytest.fixture()
def locked():
    """Turn the gate on for one test."""
    original = settings.access_password
    settings.access_password = PASSPHRASE
    gate.reset_rate_limiter()
    try:
        yield PASSPHRASE
    finally:
        settings.access_password = original
        gate.reset_rate_limiter()


def open_gate(client, passphrase: str = PASSPHRASE):
    response = client.post(
        gate.GATE_PATH, data={"password": passphrase}, follow_redirects=False
    )
    assert response.status_code == 303, response.text
    return response


# ---------------------------------------------------------------------------
# Off by default
# ---------------------------------------------------------------------------


def test_the_gate_is_off_unless_a_passphrase_is_configured(client):
    from app.config import Settings

    assert Settings(_env_file=None).access_password == ""
    # With no passphrase the app behaves exactly as before.
    assert client.get("/api/public/samples").status_code == 200
    assert client.get("/api/health").json()["accessGate"]["enabled"] is False


# ---------------------------------------------------------------------------
# Everything is shut
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", EVERY_SURFACE)
def test_every_surface_is_closed_without_the_passphrase(client, locked, path):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 401, f"{path} was reachable"


def test_api_routes_answer_json_and_flag_the_gate(client, locked):
    """So the SPA can reload into the gate instead of showing a stray error."""
    body = client.get("/api/public/samples").json()
    assert body["gate"] is True
    assert "passphrase" in body["detail"]


def test_browser_routes_answer_a_passphrase_page(client, locked):
    response = client.get("/")
    assert response.status_code == 401
    assert "text/html" in response.headers["content-type"]
    assert "Enter the access passphrase" in response.text
    # The page must stand alone: the app bundle is itself behind the gate.
    assert "/assets/" not in response.text


def test_posting_a_complaint_is_blocked_too(client, locked):
    """The public form is public only to people already past the gate."""
    response = client.post(
        "/api/public/complaints",
        json={
            "email": "outsider@example.invalid",
            "complaint": QUALITY_COMPLAINT,
            "language": "bg",
            "consent": True,
        },
    )
    assert response.status_code == 401
    assert response.json()["gate"] is True


# ---------------------------------------------------------------------------
# Getting through
# ---------------------------------------------------------------------------


def test_the_right_passphrase_opens_everything(client, locked):
    open_gate(client)
    assert client.get("/api/public/samples").status_code == 200
    assert client.get("/api/health").json()["accessGate"]["enabled"] is True


def test_the_gate_cookie_is_httponly_and_scoped(client, locked):
    response = open_gate(client)
    header = response.headers["set-cookie"]
    assert gate.COOKIE_NAME in header
    assert "HttpOnly" in header
    assert "Path=/" in header
    assert "samesite=lax" in header.lower()


def test_the_gate_does_not_replace_signing_in(client, locked):
    """It is an outer lock, not an authentication bypass."""
    open_gate(client)

    # Past the gate, the admin API still demands a session.
    assert client.get("/api/admin/cases").status_code == 401

    # sign_in() empties the cookie jar so role switching is unambiguous, which
    # takes the gate cookie with it — exactly what clearing cookies does in a
    # browser. Re-enter the gate, then use the bearer token.
    headers = sign_in(client, "agent@resolvia.invalid")
    open_gate(client)
    assert client.get("/api/admin/cases", headers=headers).status_code == 200

    # And role separation still holds.
    reference = client.post(
        "/api/public/complaints",
        json={
            "email": "gated@example.invalid",
            "complaint": QUALITY_COMPLAINT,
            "language": "bg",
            "consent": True,
        },
    ).json()["reference"]
    blocked = client.post(
        f"/api/admin/cases/{reference}/approve",
        json={"body": "x", "confirm": True},
        headers=headers,
    )
    assert blocked.status_code == 403


# ---------------------------------------------------------------------------
# The cookie cannot be forged
# ---------------------------------------------------------------------------


def test_a_made_up_cookie_is_rejected(client, locked):
    for forged in ("", "nonsense", "1.2", f"{int(time.time()) + 9999}.deadbeef"):
        client.cookies.set(gate.COOKIE_NAME, forged)
        assert client.get("/api/public/samples").status_code == 401
    client.cookies.clear()


def test_an_expired_cookie_is_rejected(client, locked):
    expired = gate.issue_token(now=time.time() - settings.access_cookie_ttl_hours * 3600 - 10)
    assert gate.token_is_valid(expired) is False
    client.cookies.set(gate.COOKIE_NAME, expired)
    assert client.get("/api/public/samples").status_code == 401
    client.cookies.clear()


def test_changing_the_passphrase_invalidates_existing_cookies(client, locked):
    token = gate.issue_token()
    assert gate.token_is_valid(token) is True

    settings.access_password = "a-different-passphrase"
    assert gate.token_is_valid(token) is False, (
        "rotating the passphrase must lock out everyone holding an old cookie"
    )


# ---------------------------------------------------------------------------
# Brute force
# ---------------------------------------------------------------------------


def test_repeated_wrong_guesses_are_rate_limited(client, locked):
    for attempt in range(gate.MAX_FAILURES_PER_IP):
        response = client.post(
            gate.GATE_PATH, data={"password": f"guess-{attempt}"},
            follow_redirects=False,
        )
        assert response.status_code == 401, f"attempt {attempt}"

    blocked = client.post(
        gate.GATE_PATH, data={"password": "guess-again"}, follow_redirects=False
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0

    # Even the correct passphrase is refused while the client is locked out,
    # so the limiter cannot be probed for a hit.
    assert client.post(
        gate.GATE_PATH, data={"password": PASSPHRASE}, follow_redirects=False
    ).status_code == 429


def test_the_limiter_keys_on_the_forwarded_client_address(client, locked):
    for attempt in range(gate.MAX_FAILURES_PER_IP):
        client.post(
            gate.GATE_PATH,
            data={"password": f"x{attempt}"},
            headers={"CF-Connecting-IP": "203.0.113.9"},
            follow_redirects=False,
        )

    assert client.post(
        gate.GATE_PATH,
        data={"password": "x"},
        headers={"CF-Connecting-IP": "203.0.113.9"},
        follow_redirects=False,
    ).status_code == 429

    # A different client is unaffected, up to the global ceiling.
    assert client.post(
        gate.GATE_PATH,
        data={"password": "x"},
        headers={"CF-Connecting-IP": "198.51.100.4"},
        follow_redirects=False,
    ).status_code == 401


def test_a_successful_entry_clears_that_client(client, locked):
    client.post(gate.GATE_PATH, data={"password": "wrong"}, follow_redirects=False)
    open_gate(client)
    assert gate._limiter.is_blocked("testclient") == 0


# ---------------------------------------------------------------------------
# Passphrase generation
# ---------------------------------------------------------------------------


def test_generated_passphrases_are_long_and_unique():
    first, second = gate.generate_passphrase(), gate.generate_passphrase()
    assert first != second
    assert len(first) >= 23
    assert first.count("-") == 3
