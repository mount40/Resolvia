"""FastAPI application factory.

Serves the JSON API and, when it has been built, the compiled Svelte bundle
from frontend/dist. No other static host is involved.
"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import seed
from .config import PROJECT_DIR, settings
from .gate import AccessGateMiddleware, gate_status
from .db import SessionLocal, create_all, session_scope
from .routers import admin_cases, admin_mail, admin_misc, admin_policies, auth, public
from .security import purge_expired_sessions
from .services import cases as case_service
from .services.analyzer import analyzer_status
from .services.mail import inbound as inbound_service

logging.basicConfig(
    level=logging.DEBUG if settings.debug else logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
log = logging.getLogger("resolvia")

FRONTEND_DIST = PROJECT_DIR / "frontend" / "dist"

_poller_stop = threading.Event()


def _poller_loop() -> None:
    """Background inbound-mail poll. Off unless explicitly enabled."""
    log.info(
        "inbound poller started (%s, every %ss)",
        settings.email_inbound_backend,
        settings.inbound_poll_seconds,
    )
    while not _poller_stop.wait(settings.inbound_poll_seconds):
        try:
            with session_scope() as db:
                outcome = inbound_service.poll_once(db)
            if outcome.processed:
                log.info("inbound poll: %s", outcome.as_dict())
        except Exception:  # pragma: no cover - the loop must not die
            log.exception("inbound poll failed")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.binds_publicly() and not settings.allow_public_bind:
        raise RuntimeError(
            f"Refusing to serve on {settings.host!r}. Resolvia binds to loopback "
            "unless RESOLVIA_ALLOW_PUBLIC_BIND=true is set deliberately."
        )

    settings.ensure_directories()
    create_all()
    with SessionLocal() as db:
        result = seed.run(db)
        purge_expired_sessions(db)
        # Intake analyses run after the response is sent, so a restart can
        # leave a case stuck in "analyzing". Put those back in the queue.
        case_service.requeue_stranded_analyses(db)
        db.commit()
    log.info("seeded %s", result)
    log.info("analyzer: %s", analyzer_status())
    if settings.access_password:
        log.info("access gate: ENABLED - a passphrase is required for every route")
    else:
        log.warning(
            "access gate: DISABLED - the whole app is reachable by anyone who "
            "can reach this port. Set RESOLVIA_ACCESS_PASSWORD before exposing it."
        )
    log.info(
        "email: outbound=%s inbound=%s outbox=%s maildrop=%s",
        settings.email_outbound_backend,
        settings.email_inbound_backend,
        settings.outbox_dir,
        settings.maildrop_dir,
    )

    poller: threading.Thread | None = None
    if settings.inbound_poll_enabled and settings.email_inbound_backend != "disabled":
        poller = threading.Thread(target=_poller_loop, name="inbound-poller", daemon=True)
        poller.start()

    try:
        yield
    finally:
        _poller_stop.set()
        if poller is not None:
            poller.join(timeout=5)


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="AI-assisted complaint triage and response drafting.",
        lifespan=lifespan,
    )

    # Added last, so it runs FIRST: nothing else sees a request that has not
    # cleared the gate.
    app.add_middleware(AccessGateMiddleware)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    for router in (
        public.router,
        auth.router,
        admin_cases.router,
        admin_policies.router,
        admin_mail.router,
        admin_misc.router,
    ):
        app.include_router(router)

    @app.get("/api/health")
    def health() -> dict:
        return {
            "ok": True,
            "app": settings.app_name,
            "environment": settings.environment,
            "analyzer": analyzer_status(),
            "boundTo": f"{settings.host}:{settings.port}",
            "accessGate": gate_status(),
            "public": settings.binds_publicly(),
        }

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal error. Check the service log."},
        )

    _mount_frontend(app)
    return app


def _mount_frontend(app: FastAPI) -> None:
    """Serve the built Svelte bundle, if there is one."""
    assets = FRONTEND_DIST / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    index = FRONTEND_DIST / "index.html"

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not found."})
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file() and _within(candidate, FRONTEND_DIST):
            return FileResponse(candidate)
        if index.is_file():
            return FileResponse(index)
        return JSONResponse(
            status_code=503,
            content={
                "detail": (
                    "The Svelte bundle has not been built. Run 'npm install && "
                    "npm run build' in the frontend directory, or use the Vite "
                    "dev server on http://127.0.0.1:5173 during development."
                )
            },
        )


def _within(candidate: Path, root: Path) -> bool:
    """Guard against path traversal out of the dist directory."""
    try:
        candidate.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


app = create_app()
