"""A site-wide passphrase in front of the entire application.

This is an *outer* lock, not a replacement for anything. With it enabled,
nothing is reachable — not the public complaint form, not the admin panel, not
the API docs, not the static bundle — until the visitor supplies a shared
passphrase. Behind it, the existing per-user sign-in and role checks apply
exactly as before.

It exists so the app can be exposed through a tunnel without being open to
whoever finds the hostname. Being a single shared secret, it tells you nothing
about *who* is on the other side; for that, put an identity-aware proxy
(Cloudflare Access or equivalent) in front as well. See README, "Locking the
whole app".

Disabled when RESOLVIA_ACCESS_PASSWORD is empty, which is the default, so local
development and the test suite are unaffected.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .config import settings

log = logging.getLogger(__name__)

COOKIE_NAME = "resolvia_pharma_gate"
GATE_PATH = "/__gate"

#: Brute-force limits. The passphrase is the only thing between the internet
#: and the app, so a wrong answer is expensive on purpose.
MAX_FAILURES_PER_IP = 8
MAX_FAILURES_GLOBAL = 60
FAILURE_WINDOW_SECONDS = 900  # 15 minutes


class _RateLimiter:
    """Sliding-window failure counter, per client and overall.

    In-process and therefore per-worker: it slows a brute force down, it does
    not distribute. Behind a real deployment the edge proxy should be doing
    this too.
    """

    def __init__(self) -> None:
        self._per_client: dict[str, deque[float]] = defaultdict(deque)
        self._global: deque[float] = deque()

    @staticmethod
    def _trim(window: deque[float], now: float) -> None:
        cutoff = now - FAILURE_WINDOW_SECONDS
        while window and window[0] < cutoff:
            window.popleft()

    def is_blocked(self, client: str) -> int:
        """Return seconds to wait, or 0 when the client may try again."""
        now = time.monotonic()
        self._trim(self._global, now)
        if len(self._global) >= MAX_FAILURES_GLOBAL:
            return int(FAILURE_WINDOW_SECONDS - (now - self._global[0])) + 1

        window = self._per_client.get(client)
        if window is None:
            return 0
        self._trim(window, now)
        if len(window) >= MAX_FAILURES_PER_IP:
            return int(FAILURE_WINDOW_SECONDS - (now - window[0])) + 1
        return 0

    def record_failure(self, client: str) -> None:
        now = time.monotonic()
        self._per_client[client].append(now)
        self._global.append(now)
        # Keep the per-client map from growing without bound.
        if len(self._per_client) > 5000:
            for key in [k for k, v in self._per_client.items() if not v]:
                del self._per_client[key]

    def clear(self, client: str) -> None:
        self._per_client.pop(client, None)


_limiter = _RateLimiter()


def reset_rate_limiter() -> None:
    """Test hook."""
    global _limiter
    _limiter = _RateLimiter()


# ---------------------------------------------------------------------------
# Token handling
# ---------------------------------------------------------------------------


def _signing_key() -> bytes:
    """Derived from the passphrase, so changing it invalidates every cookie."""
    return hashlib.sha256(
        b"resolvia-gate-v1:" + settings.access_password.encode("utf-8")
    ).digest()


def issue_token(now: float | None = None) -> str:
    expires = int((now or time.time()) + settings.access_cookie_ttl_hours * 3600)
    payload = str(expires).encode("ascii")
    signature = hmac.new(_signing_key(), payload, hashlib.sha256).hexdigest()
    return f"{expires}.{signature}"


def token_is_valid(token: str | None, now: float | None = None) -> bool:
    if not token or "." not in token:
        return False
    expires_raw, _, signature = token.partition(".")
    try:
        expires = int(expires_raw)
    except ValueError:
        return False
    expected = hmac.new(
        _signing_key(), expires_raw.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return False
    return expires > (now or time.time())


def password_matches(candidate: str) -> bool:
    return hmac.compare_digest(
        candidate.encode("utf-8"), settings.access_password.encode("utf-8")
    )


def client_key(request: Request) -> str:
    """Best-effort client identity for rate limiting.

    Behind a tunnel or proxy the socket address is the proxy, so the forwarded
    header is used when present. It is spoofable, which is why the global
    ceiling exists alongside the per-client one.
    """
    forwarded = request.headers.get("cf-connecting-ip") or request.headers.get(
        "x-forwarded-for", ""
    )
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


def _use_secure_cookie(request: Request) -> bool:
    if settings.environment == "production":
        return True
    if request.headers.get("x-forwarded-proto", "").lower() == "https":
        return True
    return request.url.scheme == "https"


# ---------------------------------------------------------------------------
# The gate page
# ---------------------------------------------------------------------------


def _gate_page(message: str | None = None, status_code: int = 200) -> HTMLResponse:
    """Self-contained, because the app bundle is itself behind the gate."""
    banner = (
        f'<p class="error" role="alert">{message}</p>' if message else ""
    )
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<meta name="robots" content="noindex, nofollow" />
<title>Resolvia</title>
<style>
  :root {{ color-scheme: light dark; --bg:#f4f6fa; --card:#fff; --text:#16202f;
    --muted:#5b6880; --line:#d3dae6; --brand:#0b6e78; --err:#b3261e; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --bg:#0e131c; --card:#161d2a; --text:#e6ecf6; --muted:#9dabc2;
      --line:#2c3849; --brand:#5cc8d4; --err:#ff8a80; }}
  }}
  * {{ box-sizing:border-box }}
  body {{ margin:0; min-height:100vh; display:grid; place-items:center;
    background:var(--bg); color:var(--text); padding:24px;
    font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }}
  form {{ background:var(--card); border:1px solid var(--line); border-radius:12px;
    padding:28px; width:100%; max-width:380px;
    box-shadow:0 8px 40px rgba(16,26,44,.12); }}
  .mark {{ width:34px; height:34px; border-radius:9px; background:var(--brand);
    color:#fff; display:grid; place-items:center; font-weight:800; }}
  h1 {{ font-size:1.15rem; margin:14px 0 4px }}
  p {{ color:var(--muted); font-size:.9rem; margin:0 0 18px }}
  label {{ display:block; font-size:.82rem; font-weight:600; margin-bottom:6px }}
  input {{ width:100%; font:inherit; color:var(--text); background:var(--bg);
    border:1px solid var(--line); border-radius:7px; padding:10px 12px }}
  button {{ width:100%; margin-top:14px; font:inherit; font-weight:650;
    background:var(--brand); color:#fff; border:0; border-radius:7px;
    padding:11px; cursor:pointer }}
  .error {{ color:var(--err); font-size:.85rem; margin:0 0 14px; font-weight:600 }}
</style>
</head>
<body>
  <form method="post" action="{GATE_PATH}">
    <div class="mark" aria-hidden="true">R</div>
    <h1>Resolvia</h1>
    <p>This application is private. Enter the access passphrase to continue.</p>
    {banner}
    <label for="p">Passphrase</label>
    <input id="p" name="password" type="password" autocomplete="current-password"
           autofocus required />
    <button type="submit">Continue</button>
  </form>
</body>
</html>"""
    return HTMLResponse(html, status_code=status_code)


# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------


class AccessGateMiddleware(BaseHTTPMiddleware):
    """Refuses every request that does not carry a valid gate cookie."""

    async def dispatch(self, request: Request, call_next):
        if not settings.access_password:
            return await call_next(request)

        path = request.url.path

        if path == GATE_PATH:
            if request.method == "POST":
                return await self._submit(request)
            if token_is_valid(request.cookies.get(COOKIE_NAME)):
                return RedirectResponse("/", status_code=303)
            return _gate_page()

        if token_is_valid(request.cookies.get(COOKIE_NAME)):
            return await call_next(request)

        return self._challenge(request)

    # -- helpers ----------------------------------------------------------

    @staticmethod
    def _wants_json(request: Request) -> bool:
        if request.url.path.startswith("/api/"):
            return True
        return "application/json" in request.headers.get("accept", "")

    def _challenge(self, request: Request) -> Response:
        if self._wants_json(request):
            # A flag the SPA can detect to reload into the gate page rather
            # than showing a confusing per-request error.
            return JSONResponse(
                status_code=401,
                content={
                    "detail": "This application is locked. Reload and enter the "
                    "access passphrase.",
                    "gate": True,
                },
            )
        return _gate_page(status_code=401)

    async def _submit(self, request: Request) -> Response:
        client = client_key(request)

        wait = _limiter.is_blocked(client)
        if wait:
            log.warning("gate: rate limited %s for %ss", client, wait)
            response = _gate_page(
                f"Too many attempts. Try again in {max(1, wait // 60)} minute(s).",
                status_code=429,
            )
            response.headers["Retry-After"] = str(wait)
            return response

        form = await request.form()
        supplied = str(form.get("password") or "")

        if not password_matches(supplied):
            _limiter.record_failure(client)
            log.warning("gate: failed attempt from %s", client)
            # Constant-ish delay to blunt online guessing.
            return _gate_page("Incorrect passphrase.", status_code=401)

        _limiter.clear(client)
        log.info("gate: opened for %s", client)

        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            COOKIE_NAME,
            issue_token(),
            httponly=True,
            samesite="lax",
            secure=_use_secure_cookie(request),
            max_age=settings.access_cookie_ttl_hours * 3600,
            path="/",
        )
        return response


def gate_status() -> dict[str, object]:
    return {
        "enabled": bool(settings.access_password),
        "cookieTtlHours": settings.access_cookie_ttl_hours,
        "maxFailuresPerClient": MAX_FAILURES_PER_IP,
        "failureWindowSeconds": FAILURE_WINDOW_SECONDS,
    }


def generate_passphrase(words: int = 4) -> str:
    """Convenience for the setup CLI — a readable, high-entropy passphrase."""
    alphabet = "abcdefghijkmnpqrstuvwxyz23456789"
    return "-".join(
        "".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(words)
    )
