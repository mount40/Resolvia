"""Database schema for Resolvia.

Everything the product outline flags as a demo limitation (localStorage policy
library, in-memory audit log, no auth) is a real table here instead.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


class Role(str, enum.Enum):
    """Role separation from implementation priority #4."""

    agent = "agent"
    compliance = "compliance"
    dpo = "dpo"
    admin = "admin"


class CaseStatus(str, enum.Enum):
    received = "received"
    analyzing = "analyzing"
    analysis_failed = "analysis_failed"
    awaiting_review = "awaiting_review"
    changes_requested = "changes_requested"
    routed_compliance = "routed_compliance"
    approved = "approved"
    sending = "sending"
    sent = "sent"
    send_failed = "send_failed"
    closed = "closed"


class Routing(str, enum.Enum):
    auto_draft = "auto_draft"
    human_required = "human_required"


class Severity(str, enum.Enum):
    low = "low"
    medium = "medium"
    high = "high"


class Channel(str, enum.Enum):
    web_form = "web_form"
    email = "email"
    agent_console = "agent_console"


class EmailStatus(str, enum.Enum):
    queued = "queued"
    sent = "sent"
    simulated = "simulated"
    failed = "failed"
    blocked = "blocked"


class InboundKind(str, enum.Enum):
    complaint = "complaint"
    approval = "approval"
    unknown = "unknown"


class InboundStatus(str, enum.Enum):
    pending = "pending"
    processed = "processed"
    rejected = "rejected"


# ---------------------------------------------------------------------------
# People and sessions
# ---------------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.agent)
    password_hash: Mapped[str] = mapped_column(String(256))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    sessions: Mapped[list["AuthSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    @property
    def label(self) -> str:
        return f"{self.full_name} <{self.email}>"


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="sessions")


# ---------------------------------------------------------------------------
# Policy library (multi-user, versioned — replaces localStorage)
# ---------------------------------------------------------------------------


class PolicyDocument(Base):
    __tablename__ = "policy_documents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(300), index=True)
    text: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    updated_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    updated_by: Mapped[User | None] = relationship()
    revisions: Mapped[list["PolicyRevision"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="PolicyRevision.version.desc()",
    )


class PolicyRevision(Base):
    """Immutable history so a citation can be traced to the text as it stood."""

    __tablename__ = "policy_revisions"
    __table_args__ = (UniqueConstraint("document_id", "version"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("policy_documents.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text)
    change_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    document: Mapped[PolicyDocument] = relationship(back_populates="revisions")
    created_by: Mapped[User | None] = relationship()


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------


class CaseSequence(Base):
    """Per-year counter behind the BG-BNK-{year}-{4 digits} reference."""

    __tablename__ = "case_sequences"

    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_seq: Mapped[int] = mapped_column(Integer, default=0)


class Case(Base):
    __tablename__ = "cases"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    reference: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    year: Mapped[int] = mapped_column(Integer, index=True)
    sequence: Mapped[int] = mapped_column(Integer)

    # Intake
    channel: Mapped[Channel] = mapped_column(Enum(Channel), default=Channel.web_form)
    complainant_email: Mapped[str] = mapped_column(String(320), index=True)
    complainant_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    complaint_text: Mapped[str] = mapped_column(Text)
    # The language the reply envelope is built in (bg/en templates exist).
    reply_language: Mapped[str] = mapped_column(String(2), default="bg")
    # What the analyzer detected the customer actually wrote in, which may be
    # a language we have no envelope template for. The drafted body follows
    # this; the subject line and footer fall back to English.
    detected_language: Mapped[str | None] = mapped_column(String(5), nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )

    # Analysis output
    status: Mapped[CaseStatus] = mapped_column(
        Enum(CaseStatus), default=CaseStatus.received, index=True
    )
    category: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    severity: Mapped[Severity | None] = mapped_column(Enum(Severity), nullable=True)
    regulatory_flags: Mapped[list[str]] = mapped_column(JSON, default=list)
    routing: Mapped[Routing | None] = mapped_column(Enum(Routing), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    cited_policy_id: Mapped[str | None] = mapped_column(
        ForeignKey("policy_documents.id", ondelete="SET NULL"), nullable=True
    )
    cited_policy_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    cited_policy_excerpt: Mapped[str | None] = mapped_column(String(500), nullable=True)
    internal_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    customer_draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    handoff_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Ordered plan for whoever handles the case, and an optional starting-point
    # reply for human-only cases. Internal: never rendered into an email or
    # exposed on the public status lookup, and suggested_reply is deliberately
    # separate from customer_draft so it cannot reach approve-and-send.
    handling_plan: Mapped[list[dict]] = mapped_column(JSON, default=list)
    suggested_reply: Mapped[str | None] = mapped_column(Text, nullable=True)
    analyzer_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    analyzer_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    analysis_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    analysis_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    analyzed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Denormalized copy of is_data_protection. Access control has to be a SQL
    # predicate: filtering restricted cases out in Python after a LIMIT would
    # silently shrink a page, and would leak them into aggregate counts.
    is_restricted: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    # SLA snapshot (recomputed on read, stored so overdue cases can be queried)
    deadline_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    deadline_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    escalation_body: Mapped[str | None] = mapped_column(String(200), nullable=True)
    secondary_ceiling_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    # Review and delivery
    assigned_to_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approved_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_channel: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    assigned_to: Mapped[User | None] = relationship(foreign_keys=[assigned_to_id])
    approved_by: Mapped[User | None] = relationship(foreign_keys=[approved_by_id])
    cited_policy: Mapped[PolicyDocument | None] = relationship()
    audit_events: Mapped[list["AuditEvent"]] = relationship(
        back_populates="case",
        cascade="all, delete-orphan",
        order_by="AuditEvent.seq.desc()",
    )
    emails: Mapped[list["OutboundEmail"]] = relationship(
        back_populates="case",
        cascade="all, delete-orphan",
        order_by="OutboundEmail.seq.desc()",
    )

    @property
    def is_data_protection(self) -> bool:
        return self.category == "data_protection" or "data_protection" in (
            self.regulatory_flags or []
        )

    def refresh_restriction(self) -> None:
        self.is_restricted = self.is_data_protection


# ---------------------------------------------------------------------------
# Audit trail (persisted, unlike the demo's in-memory log)
# ---------------------------------------------------------------------------


class AuditEvent(Base):
    __tablename__ = "audit_events"

    # Ordering is by seq, not created_at. On Windows datetime.now() has ~15 ms
    # granularity, so every event written inside one request shares a
    # timestamp and cannot be ordered by it -- which would make the log unable
    # to show that an approval preceded the send it authorised.
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(
        String(32), unique=True, index=True, default=new_id
    )
    case_id: Mapped[str | None] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), nullable=True, index=True
    )
    case_reference: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_label: Mapped[str] = mapped_column(String(300), default="system")
    action: Mapped[str] = mapped_column(String(64), index=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )

    case: Mapped[Case | None] = relationship(back_populates="audit_events")
    actor: Mapped[User | None] = relationship()


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------


class OutboundEmail(Base):
    __tablename__ = "outbound_emails"

    # Monotonic, for the same reason as AuditEvent.seq.
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(
        String(32), unique=True, index=True, default=new_id
    )
    case_id: Mapped[str | None] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), nullable=True, index=True
    )
    message_id: Mapped[str] = mapped_column(String(200), index=True)
    to_address: Mapped[str] = mapped_column(String(320))
    from_address: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(500))
    body_text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(40), default="case_reply")
    status: Mapped[EmailStatus] = mapped_column(
        Enum(EmailStatus), default=EmailStatus.queued, index=True
    )
    backend: Mapped[str] = mapped_column(String(32), default="filesystem")
    artifact_path: Mapped[str | None] = mapped_column(String(600), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    case: Mapped[Case | None] = relationship(back_populates="emails")


class InboundEmail(Base):
    __tablename__ = "inbound_emails"

    # Monotonic, for the same reason as AuditEvent.seq.
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(
        String(32), unique=True, index=True, default=new_id
    )
    message_id: Mapped[str] = mapped_column(String(300), unique=True, index=True)
    from_address: Mapped[str] = mapped_column(String(320), index=True)
    from_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    to_address: Mapped[str | None] = mapped_column(String(320), nullable=True)
    subject: Mapped[str] = mapped_column(String(500), default="")
    body_text: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[InboundKind] = mapped_column(
        Enum(InboundKind), default=InboundKind.unknown
    )
    status: Mapped[InboundStatus] = mapped_column(
        Enum(InboundStatus), default=InboundStatus.pending, index=True
    )
    source: Mapped[str] = mapped_column(String(32), default="maildrop")
    artifact_path: Mapped[str | None] = mapped_column(String(600), nullable=True)
    case_id: Mapped[str | None] = mapped_column(
        ForeignKey("cases.id", ondelete="SET NULL"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    case: Mapped[Case | None] = relationship()
