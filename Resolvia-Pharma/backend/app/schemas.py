"""Pydantic request and response models.

Response fields use camelCase because the Svelte UI consumes them directly.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

LanguageCode = Literal["bg", "en"]


class CamelModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, from_attributes=True)


# ---------------------------------------------------------------------------
# Public intake
# ---------------------------------------------------------------------------


class ComplaintSubmission(BaseModel):
    """The public complaint form. Email is mandatory: it is where the
    approved reply is delivered."""

    email: EmailStr
    fullName: str | None = Field(default=None, max_length=200)
    complaint: str = Field(min_length=30, max_length=20_000)
    language: LanguageCode = "bg"
    consent: bool = Field(
        description="The submitter confirms the reply may be emailed to them."
    )

    @field_validator("complaint")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("The complaint text cannot be blank.")
        return value.strip()

    @field_validator("consent")
    @classmethod
    def _must_consent(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Consent to be contacted by email is required.")
        return value


class ComplaintReceipt(CamelModel):
    reference: str
    status: str
    receivedAt: datetime
    acknowledgementSent: bool
    message: str


class ComplaintStatusPublic(CamelModel):
    """What a customer may see about their own case — deliberately thin.

    No category, severity, internal summary or draft: those are internal.
    """

    reference: str
    status: str
    receivedAt: datetime
    deadlineDate: date | None
    replySentAt: datetime | None


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class UserOut(CamelModel):
    id: str
    email: str
    fullName: str = Field(validation_alias="full_name")
    role: str
    isActive: bool = Field(validation_alias="is_active")

    @field_validator("role", mode="before")
    @classmethod
    def _role_value(cls, value: Any) -> str:
        return getattr(value, "value", value)


class SessionOut(CamelModel):
    user: UserOut
    permissions: list[str]
    expiresAt: datetime


# ---------------------------------------------------------------------------
# Policy library
# ---------------------------------------------------------------------------


class PolicyCreate(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    text: str = Field(min_length=10)
    changeNote: str | None = Field(default=None, max_length=500)


class PolicyUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=300)
    text: str | None = Field(default=None, min_length=10)
    isActive: bool | None = None
    changeNote: str | None = Field(default=None, max_length=500)


class PolicyRevisionOut(CamelModel):
    id: str
    version: int
    title: str
    changeNote: str | None = Field(default=None, validation_alias="change_note")
    createdAt: datetime = Field(validation_alias="created_at")
    createdBy: str | None = None


class PolicyOut(CamelModel):
    id: str
    title: str
    text: str
    version: int
    isActive: bool = Field(validation_alias="is_active")
    createdAt: datetime = Field(validation_alias="created_at")
    updatedAt: datetime = Field(validation_alias="updated_at")
    updatedBy: str | None = None
    revisionCount: int = 0


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------


class CaseSummary(CamelModel):
    id: str
    reference: str
    status: str
    channel: str
    category: str | None
    categoryLabel: str | None
    severity: str | None
    routing: str | None
    regulatoryFlags: list[str]
    complainantEmail: str
    complainantName: str | None
    replyLanguage: str
    detectedLanguage: str | None = None
    receivedAt: datetime
    deadlineDate: date | None
    daysRemaining: int | None
    urgency: str | None
    assignedTo: str | None
    confidence: float | None
    excerpt: str


class EmailOut(CamelModel):
    id: str
    kind: str
    status: str
    backend: str
    toAddress: str
    subject: str
    bodyText: str
    artifactPath: str | None
    error: str | None
    createdAt: datetime
    sentAt: datetime | None


class AuditEventOut(CamelModel):
    id: str
    caseReference: str | None
    actorLabel: str
    action: str
    detail: dict
    createdAt: datetime


class CaseDetail(CaseSummary):
    complaintText: str
    internalSummary: str | None
    customerDraft: str | None
    handoffNote: str | None
    handlingPlan: list[dict] = []
    suggestedReply: str | None = None
    citedPolicyId: str | None
    citedPolicyTitle: str | None
    citedPolicyExcerpt: str | None
    analyzerName: str | None
    analyzerModel: str | None
    analysisErrorCode: str | None
    analysisErrorMessage: str | None
    analyzedAt: datetime | None
    approvedBy: str | None
    approvedAt: datetime | None
    approvalChannel: str | None
    sentAt: datetime | None
    closedAt: datetime | None
    sla: dict | None
    canApprove: bool
    approvalBlockedReason: str | None
    emails: list[EmailOut]
    auditTrail: list[AuditEventOut]


class CaseCreateInternal(BaseModel):
    """Agent console intake — same shape as the public form minus consent."""

    email: EmailStr
    fullName: str | None = Field(default=None, max_length=200)
    complaint: str = Field(min_length=10, max_length=20_000)
    language: LanguageCode = "bg"
    analyzeNow: bool = True


class DraftSave(BaseModel):
    body: str = Field(min_length=1, max_length=20_000)


class ApproveRequest(BaseModel):
    body: str = Field(min_length=1, max_length=20_000)
    confirm: bool = Field(
        default=False,
        description="Explicit confirmation that a human has read the reply.",
    )

    @field_validator("confirm")
    @classmethod
    def _must_confirm(cls, value: bool) -> bool:
        if not value:
            raise ValueError(
                "Approval requires explicit confirmation that the reply was reviewed."
            )
        return value


class NoteRequest(BaseModel):
    note: str = Field(default="", max_length=2000)


class AssignRequest(BaseModel):
    userId: str | None = None


# ---------------------------------------------------------------------------
# Mail console
# ---------------------------------------------------------------------------


class InboundEmailOut(CamelModel):
    id: str
    messageId: str
    fromAddress: str
    fromName: str | None
    toAddress: str | None
    subject: str
    bodyText: str
    kind: str
    status: str
    source: str
    caseReference: str | None
    note: str | None
    receivedAt: datetime
    processedAt: datetime | None


class MaildropDrop(BaseModel):
    """Writes a message into the local maildrop so the channel can be
    exercised without a mail server."""

    fromAddress: EmailStr
    fromName: str | None = Field(default=None, max_length=200)
    subject: str = Field(default="", max_length=500)
    body: str = Field(min_length=1, max_length=20_000)


class PollResult(CamelModel):
    processed: int
    complaints: int
    approvals: int
    rejected: int
    skipped: int
    notes: list[str]


# ---------------------------------------------------------------------------
# Meta
# ---------------------------------------------------------------------------


class SampleComplaint(CamelModel):
    id: str
    label: str
    categoryHint: str
    text: str


class SystemStatus(CamelModel):
    appName: str
    environment: str
    analyzer: dict
    rules: dict
    email: dict
    demoLimitations: list[str]
