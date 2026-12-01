"""Runtime configuration for the Resolvia backend.

Every setting can be overridden through an environment variable prefixed with
``RESOLVIA_`` or through a ``.env`` file next to the ``backend`` directory.

Safety posture
--------------
The defaults in this module are deliberately *offline*:

* the HTTP server binds to loopback only, and refuses any other interface
  unless ``RESOLVIA_ALLOW_PUBLIC_BIND`` is explicitly turned on;
* the complaint analyzer runs a local, deterministic rule engine and makes no
  network calls;
* outbound email is written to a filesystem outbox instead of being sent;
* inbound email is read from a filesystem maildrop instead of a real mailbox.

Switching any of those to their networked counterparts is a conscious,
documented act (see ``.env.example`` and ``README.md``).
"""

from __future__ import annotations

import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RESOLVIA_",
        env_file=(PROJECT_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- Application -----------------------------------------------------
    app_name: str = "Resolvia — Pharma Complaint Aide"
    environment: Literal["local", "staging", "production"] = "local"
    debug: bool = True

    # ---- HTTP binding ----------------------------------------------------
    host: str = "127.0.0.1"
    port: int = 8001
    # Refuses to start on a non-loopback interface unless this is flipped on.
    allow_public_bind: bool = False
    # Vite dev server origins. Only loopback origins by default.
    cors_origins: str = "http://127.0.0.1:5174,http://localhost:5174"

    # ---- Storage ---------------------------------------------------------
    var_dir: Path = BACKEND_DIR / "var"
    # How long a SQLite writer waits for the lock before raising "database is
    # locked". Only relevant on SQLite; ignored for other backends.
    sqlite_busy_timeout_seconds: float = 30.0
    database_url: str = ""

    # ---- Site-wide access gate -------------------------------------------
    # A single shared passphrase in front of the ENTIRE app: the public form,
    # the admin panel, the API and the docs. Empty disables it, which is the
    # default. Set it before exposing the app through a tunnel.
    #
    # This is an outer lock only. It proves someone knows a secret, not who
    # they are, and it does not replace the per-user sign-in behind it.
    access_password: str = ""
    # How long a visitor stays past the gate before re-entering it.
    access_cookie_ttl_hours: int = 720

    # ---- Authentication --------------------------------------------------
    session_ttl_hours: int = 12
    # Demo accounts are seeded on first start unless this is turned off.
    seed_demo_users: bool = True
    seed_demo_password: str = "resolvia-demo"

    # ---- Analyzer --------------------------------------------------------
    # "anthropic" is the product: Claude reads the complaint and drafts the
    # reply. "local_rules" is a keyword stand-in that makes no network calls,
    # for development on a machine with no key. "auto" uses Claude when a key
    # is configured and falls back to the stand-in when it is not.
    analyzer: Literal[
        "auto", "local_rules", "anthropic", "openai_compatible"
    ] = "auto"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-opus-5"
    # Thinking depth and token spend: low | medium | high | xhigh | max.
    # Deciding whether a reply is legally safe deserves at least "high".
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    anthropic_max_tokens: int = 16000
    anthropic_max_retries: int = 2

    # ---- Open / self-hosted models ---------------------------------------
    # Any OpenAI-compatible server. The point is that complaint text never
    # leaves the company's network:
    #   Ollama     http://127.0.0.1:11434/v1
    #   vLLM       http://127.0.0.1:8000/v1
    #   llama.cpp  http://127.0.0.1:8080/v1
    #   LM Studio  http://127.0.0.1:1234/v1
    openai_base_url: str = ""
    openai_model: str = ""
    openai_api_key: str = ""
    # json_schema constrains decoding to the shape and is much the most
    # reliable. The analyzer falls back automatically if the server says no.
    openai_structured_mode: Literal["json_schema", "json_object", "none"] = (
        "json_schema"
    )
    openai_temperature: float = 0.2
    openai_max_tokens: int = 4000
    openai_max_retries: int = 2
    openai_timeout_seconds: float = 300.0
    analyzer_timeout_seconds: float = 120.0
    # Below this confidence the case is forced to human review.
    analyzer_confidence_floor: float = 0.55

    # ---- Outbound email --------------------------------------------------
    # filesystem = write .eml to var/outbox (default, offline)
    # console    = log the message only
    # smtp       = real delivery, requires smtp_host
    email_outbound_backend: Literal["filesystem", "console", "smtp"] = "filesystem"
    email_from: str = "complaints@resolvia.invalid"
    email_from_name: str = "Demo Pharma Complaints Team"
    email_reply_to: str = "complaints@resolvia.invalid"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    # A fixed acknowledgement of receipt. Not a reply, so it is not subject
    # to the approval gate; set to false to send nothing without approval.
    send_acknowledgements: bool = True
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    smtp_timeout_seconds: float = 20.0

    # ---- Inbound email ---------------------------------------------------
    # maildrop = read .eml/.json files from var/maildrop (default, offline)
    # imap     = real mailbox polling, requires imap_host
    # disabled = no inbound channel at all
    email_inbound_backend: Literal["maildrop", "imap", "disabled"] = "maildrop"
    inbound_poll_enabled: bool = False
    inbound_poll_seconds: int = 60
    imap_host: str = ""
    imap_port: int = 993
    imap_username: str = ""
    imap_password: str = ""
    imap_folder: str = "INBOX"
    imap_ssl: bool = True
    imap_timeout_seconds: float = 30.0

    # ---- Email-driven approvals -----------------------------------------
    # Approving a customer-facing reply over email is convenient but weak
    # authentication. Off by default; see README "Email approval caveats".
    allow_email_approvals: bool = False
    approval_email_secret: str = ""
    # Comma separated list of addresses allowed to approve over email.
    approval_email_allowlist: str = ""

    @field_validator("email_from", "email_reply_to", mode="after")
    @classmethod
    def _no_empty_address(cls, value: str, info) -> str:
        """An empty .env line would otherwise render as "Name <>".

        pydantic-settings treats RESOLVIA_EMAIL_FROM= as the empty string, not
        as absent, so a half-filled .env silently produces an unusable From
        header. Fall back to the field default instead.
        """
        if value.strip():
            return value
        default = cls.model_fields[info.field_name].default
        return default

    @field_validator("var_dir", mode="after")
    @classmethod
    def _resolve_var_dir(cls, value: Path) -> Path:
        return value if value.is_absolute() else (BACKEND_DIR / value).resolve()

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.var_dir / 'resolvia.db').as_posix()}"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def approval_allowlist(self) -> set[str]:
        return {
            a.strip().lower()
            for a in self.approval_email_allowlist.split(",")
            if a.strip()
        }

    @property
    def outbox_dir(self) -> Path:
        return self.var_dir / "outbox"

    @property
    def maildrop_dir(self) -> Path:
        return self.var_dir / "maildrop"

    @property
    def maildrop_processed_dir(self) -> Path:
        return self.var_dir / "maildrop" / "_processed"

    @property
    def maildrop_failed_dir(self) -> Path:
        return self.var_dir / "maildrop" / "_failed"

    def binds_publicly(self) -> bool:
        """True when ``host`` is something other than a loopback address."""
        if self.host in {"localhost", ""}:
            return False
        try:
            return not ipaddress.ip_address(self.host).is_loopback
        except ValueError:
            # A hostname we cannot classify is treated as public, on purpose.
            return True

    def ensure_directories(self) -> None:
        for directory in (
            self.var_dir,
            self.outbox_dir,
            self.maildrop_dir,
            self.maildrop_processed_dir,
            self.maildrop_failed_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings


settings = get_settings()
