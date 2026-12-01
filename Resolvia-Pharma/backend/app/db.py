"""SQLAlchemy engine, session factory and the FastAPI session dependency."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


def _build_engine() -> Engine:
    url = settings.resolved_database_url
    connect_args: dict[str, object] = {}
    if url.startswith("sqlite"):
        # The inbound-mail poller and background analyses run on worker threads.
        connect_args["check_same_thread"] = False
        # SQLite allows one writer at a time. The default 5s before giving up
        # with "database is locked" is short enough that a couple of writes
        # landing together can fail outright; wait instead.
        connect_args["timeout"] = settings.sqlite_busy_timeout_seconds
    return create_engine(url, echo=False, future=True, connect_args=connect_args)


engine = _build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_connection, _record) -> None:
    """Foreign keys are off by default in SQLite; the schema relies on them."""
    if not settings.resolved_database_url.startswith("sqlite"):
        return
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    # WAL lets readers carry on while a write is in flight, so the UI stays
    # responsive while a case is being written.
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute(
        f"PRAGMA busy_timeout={int(settings.sqlite_busy_timeout_seconds * 1000)}"
    )
    cursor.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Standalone session for background work (the inbound-mail poller)."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def create_all() -> None:
    from . import models  # noqa: F401  (registers the mappers)

    Base.metadata.create_all(bind=engine)
