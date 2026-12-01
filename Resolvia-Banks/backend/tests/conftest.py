"""Test fixtures.

The environment is configured before app.config is imported, so each run gets
its own SQLite file, outbox and maildrop under a temporary directory.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

_TMP = Path(tempfile.mkdtemp(prefix="resolvia-tests-"))

os.environ.update(
    {
        # Every setting the suite depends on is pinned here, including the ones
        # whose default is already what we want. A developer's .env is read by
        # Settings() and would otherwise change what the tests are testing —
        # a local RESOLVIA_ACCESS_PASSWORD once gated the entire suite.
        "RESOLVIA_ACCESS_PASSWORD": "",
        "RESOLVIA_ALLOW_PUBLIC_BIND": "false",
        "RESOLVIA_HOST": "127.0.0.1",
        "RESOLVIA_EMAIL_FROM": "complaints@resolvia.invalid",
        "RESOLVIA_EMAIL_REPLY_TO": "complaints@resolvia.invalid",
        "RESOLVIA_ANTHROPIC_API_KEY": "",
        "RESOLVIA_SEND_ACKNOWLEDGEMENTS": "true",
        "RESOLVIA_VAR_DIR": str(_TMP),
        "RESOLVIA_DATABASE_URL": f"sqlite:///{(_TMP / 'test.db').as_posix()}",
        "RESOLVIA_ENVIRONMENT": "local",
        "RESOLVIA_DEBUG": "false",
        "RESOLVIA_ANALYZER": "local_rules",
        "RESOLVIA_EMAIL_OUTBOUND_BACKEND": "filesystem",
        "RESOLVIA_EMAIL_INBOUND_BACKEND": "maildrop",
        "RESOLVIA_INBOUND_POLL_ENABLED": "false",
        "RESOLVIA_SEED_DEMO_USERS": "true",
        "RESOLVIA_SEED_DEMO_PASSWORD": "test-password",
        "RESOLVIA_ALLOW_EMAIL_APPROVALS": "false",
        "RESOLVIA_APPROVAL_EMAIL_SECRET": "s3cret-token",
        "RESOLVIA_APPROVAL_EMAIL_ALLOWLIST": "compliance@resolvia.invalid",
    }
)

from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402

DEMO_PASSWORD = "test-password"


@pytest.fixture(scope="session", autouse=True)
def _cleanup():
    yield
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def sign_in(client: TestClient, email: str) -> dict[str, str]:
    """Return an Authorization header for one of the seeded demo accounts."""
    response = client.post(
        "/api/auth/login", json={"email": email, "password": DEMO_PASSWORD}
    )
    assert response.status_code == 200, response.text
    # Clear the session cookie so each request authenticates by header only,
    # keeping role switching inside one test unambiguous.
    client.cookies.clear()
    return {"Authorization": f"Bearer {response.json()['token']}"}


@pytest.fixture()
def agent(client) -> dict[str, str]:
    return sign_in(client, "agent@resolvia.invalid")


@pytest.fixture()
def compliance(client) -> dict[str, str]:
    return sign_in(client, "compliance@resolvia.invalid")


@pytest.fixture()
def dpo(client) -> dict[str, str]:
    return sign_in(client, "dpo@resolvia.invalid")


@pytest.fixture()
def admin(client) -> dict[str, str]:
    return sign_in(client, "admin@resolvia.invalid")


@pytest.fixture()
def outbox_dir() -> Path:
    return settings.outbox_dir


@pytest.fixture()
def maildrop_dir() -> Path:
    return settings.maildrop_dir


FEE_COMPLAINT = (
    "От три месеца ми се начислява такса за поддръжка на сметка в размер на "
    "6,90 лв., въпреки че при откриването ѝ ми беше казано, че при постъпваща "
    "заплата такава такса не се дължи. Моля да я сторнирате."
)

GDPR_COMPLAINT = (
    "Искам да упражня правото си да бъда забравен и да поискам заличаване на "
    "личните ми данни, както и копие от всички данни, които обработвате за мен. "
    "Оттеглям съгласието си за маркетингови съобщения."
)

FRAUD_COMPLAINT = (
    "Получих SMS уж от банката с линк и въведох данните от картата си. Днес от "
    "сметката ми са източени 4 800 лв. Това е измама и подадох сигнал в полицията."
)


def submit(client: TestClient, text: str, email: str = "ivan@example.invalid") -> dict:
    response = client.post(
        "/api/public/complaints",
        json={
            "email": email,
            "fullName": "Иван Петров",
            "complaint": text,
            "language": "bg",
            "consent": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def find_case(client: TestClient, headers: dict[str, str], reference: str) -> dict:
    response = client.get(f"/api/admin/cases/{reference}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()
