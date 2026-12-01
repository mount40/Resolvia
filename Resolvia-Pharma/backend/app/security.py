"""Password hashing, session tokens and role checks.

Deliberately stdlib-only: PBKDF2-HMAC-SHA256 from hashlib and secrets for
token generation, so the demo has real authentication without pulling in a
crypto dependency. A production deployment would sit behind the company's own
SSO instead of this table.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import settings
from .models import AuthSession, Role, User

_ITERATIONS = 240_000
_ALGO = "pbkdf2_sha256"


# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return f"{_ALGO}${_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algo, iterations, salt_hex, digest_hex = encoded.split("$")
        if algo != _ALGO:
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------

SESSION_COOKIE = "resolvia_pharma_session"


def create_session(db: Session, user: User) -> AuthSession:
    token = secrets.token_urlsafe(32)
    session = AuthSession(
        token=token,
        user_id=user.id,
        expires_at=datetime.now(timezone.utc)
        + timedelta(hours=settings.session_ttl_hours),
    )
    db.add(session)
    db.flush()
    return session


def resolve_session(db: Session, token: str | None) -> User | None:
    if not token:
        return None
    session = db.get(AuthSession, token)
    if session is None:
        return None
    expires_at = session.expires_at
    if expires_at.tzinfo is None:  # SQLite hands back naive datetimes
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        db.delete(session)
        db.flush()
        return None
    user = db.get(User, session.user_id)
    return user if user and user.is_active else None


def destroy_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(AuthSession).where(AuthSession.token == token))


def purge_expired_sessions(db: Session) -> int:
    result = db.execute(
        delete(AuthSession).where(AuthSession.expires_at < datetime.now(timezone.utc))
    )
    return result.rowcount or 0


def authenticate(db: Session, email: str, password: str) -> User | None:
    user = db.execute(
        select(User).where(User.email == email.strip().lower())
    ).scalar_one_or_none()
    if user is None or not user.is_active:
        # Burn a comparable amount of time so a missing account is not
        # distinguishable from a wrong password by timing alone.
        hash_password(password)
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------

#: Who may do what. Checked server-side on every mutating route.
PERMISSIONS: dict[str, set[Role]] = {
    "case.view": {Role.agent, Role.compliance, Role.dpo, Role.admin},
    "case.analyze": {Role.agent, Role.compliance, Role.dpo, Role.admin},
    "case.edit_draft": {Role.agent, Role.compliance, Role.admin},
    "case.request_changes": {Role.agent, Role.compliance, Role.dpo, Role.admin},
    "case.route_compliance": {Role.agent, Role.compliance, Role.dpo, Role.admin},
    "case.assign": {Role.compliance, Role.admin},
    "case.close": {Role.compliance, Role.dpo, Role.admin},
    # Approving a customer-facing reply is the gated action.
    "case.approve_send": {Role.compliance, Role.admin},
    # Data-protection cases are the DPO's, per the escalation rule.
    "case.view_data_protection": {Role.dpo, Role.admin},
    "policy.view": {Role.agent, Role.compliance, Role.dpo, Role.admin},
    "policy.manage": {Role.compliance, Role.admin},
    "audit.view": {Role.agent, Role.compliance, Role.dpo, Role.admin},
    "mail.view": {Role.compliance, Role.dpo, Role.admin},
    "mail.poll": {Role.compliance, Role.admin},
    "user.manage": {Role.admin},
    "settings.view": {Role.agent, Role.compliance, Role.dpo, Role.admin},
}


def has_permission(user: User, permission: str) -> bool:
    return user.role in PERMISSIONS.get(permission, set())


def permissions_for(user: User) -> list[str]:
    return sorted(name for name, roles in PERMISSIONS.items() if user.role in roles)
