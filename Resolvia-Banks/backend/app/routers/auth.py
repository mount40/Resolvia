"""Sign-in, sign-out and the current session."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..deps import current_user
from ..models import User
from ..schemas import LoginRequest, SessionOut, UserOut
from ..security import (
    SESSION_COOKIE,
    authenticate,
    create_session,
    destroy_session,
    permissions_for,
    resolve_session,
)
from ..services import cases as case_service

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _token_from(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(SESSION_COOKIE)


@router.post("/login")
def login(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> dict:
    user = authenticate(db, str(payload.email), payload.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email address or password.",
        )
    session = create_session(db, user)
    case_service.record_event(
        db, "user_signed_in", actor=user, detail={"role": user.role.value}
    )
    db.commit()

    response.set_cookie(
        SESSION_COOKIE,
        session.token,
        httponly=True,
        samesite="lax",
        # The demo runs over plain HTTP on loopback; a deployment behind TLS
        # should set RESOLVIA_ENVIRONMENT=production to mark the cookie secure.
        secure=settings.environment == "production",
        max_age=settings.session_ttl_hours * 3600,
        path="/",
    )
    return {
        "token": session.token,
        "session": SessionOut(
            user=UserOut.model_validate(user),
            permissions=permissions_for(user),
            expiresAt=session.expires_at,
        ).model_dump(),
    }


@router.post("/logout")
def logout(
    request: Request, response: Response, db: Session = Depends(get_db)
) -> dict:
    token = _token_from(request)
    user = resolve_session(db, token)
    destroy_session(db, token)
    if user:
        case_service.record_event(db, "user_signed_out", actor=user)
    db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/session", response_model=SessionOut)
def whoami(
    request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)
) -> SessionOut:
    token = _token_from(request)
    from ..models import AuthSession

    session = db.get(AuthSession, token) if token else None
    expires = session.expires_at if session else datetime.now(timezone.utc)
    return SessionOut(
        user=UserOut.model_validate(user),
        permissions=permissions_for(user),
        expiresAt=expires,
    )
