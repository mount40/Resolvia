"""Development entrypoint.

    python backend/run.py

Binds to loopback. Serving on any other interface requires setting
RESOLVIA_ALLOW_PUBLIC_BIND=true, which the application also re-checks at
startup.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn  # noqa: E402

from app.config import settings  # noqa: E402


def main() -> int:
    if settings.binds_publicly() and not settings.allow_public_bind:
        print(
            f"Refusing to bind to {settings.host!r}.\n"
            "Resolvia serves on loopback only. If you really mean to expose it, "
            "set RESOLVIA_ALLOW_PUBLIC_BIND=true.",
            file=sys.stderr,
        )
        return 2

    print(f"Resolvia API on http://{settings.host}:{settings.port}")
    print(f"   docs        http://{settings.host}:{settings.port}/docs")
    print(f"   outbox      {settings.outbox_dir}")
    print(f"   maildrop    {settings.maildrop_dir}")
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
        reload_dirs=[str(Path(__file__).resolve().parent / "app")],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
