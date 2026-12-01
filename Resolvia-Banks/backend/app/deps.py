"""FastAPI dependencies: the current user and permission guards."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from .db import get_db
from .models import Case, Role, User
from .security import SESSION_COOKIE, has_permission, resolve_session


def _token_from(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(SESSION_COOKIE)


def current_user(
    request: Request, db: Session = Depends(get_db)
) -> User:
    user = resolve_session(db, _token_from(request))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in to continue.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require(permission: str) -> Callable[..., User]:
    """Dependency factory: require one named permission."""

    def guard(user: User = Depends(current_user)) -> User:
        if not has_permission(user, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Your role ({user.role.value}) cannot perform this action.",
            )
        return user

    return guard


def assert_may_see_case(user: User, case: Case) -> None:
    """Data-protection cases belong to the DPO, per the escalation rule."""
    if case.is_data_protection and user.role not in {Role.dpo, Role.admin}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "This is a data-protection case. Only the Data Protection Officer "
                "may view it."
            ),
        )
