"""Policy library: the multi-user, versioned replacement for localStorage."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import require
from ..models import PolicyDocument, PolicyRevision, User
from ..schemas import PolicyCreate, PolicyOut, PolicyRevisionOut, PolicyUpdate
from ..serializers import policy_out, policy_revision_out
from ..services import cases as case_service

router = APIRouter(prefix="/api/admin/policies", tags=["admin:policies"])

ALLOWED_UPLOAD_SUFFIXES = {".txt", ".md"}
MAX_UPLOAD_BYTES = 512_000


def _load(db: Session, policy_id: str) -> PolicyDocument:
    document = db.get(PolicyDocument, policy_id)
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Policy document not found.")
    return document


def _snapshot(db: Session, document: PolicyDocument, note: str | None, user: User) -> None:
    db.add(
        PolicyRevision(
            document_id=document.id,
            version=document.version,
            title=document.title,
            text=document.text,
            change_note=note,
            created_by_id=user.id,
        )
    )


@router.get("", response_model=list[PolicyOut])
def list_policies(
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    _: User = Depends(require("policy.view")),
) -> list[PolicyOut]:
    query = select(PolicyDocument).order_by(PolicyDocument.title)
    if not include_inactive:
        query = query.where(PolicyDocument.is_active.is_(True))
    return [policy_out(row) for row in db.execute(query).scalars()]


@router.post("", response_model=PolicyOut, status_code=status.HTTP_201_CREATED)
def create_policy(
    payload: PolicyCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require("policy.manage")),
) -> PolicyOut:
    document = PolicyDocument(
        title=payload.title.strip(),
        text=payload.text.strip(),
        version=1,
        updated_by_id=user.id,
    )
    db.add(document)
    db.flush()
    _snapshot(db, document, payload.changeNote or "Created.", user)
    case_service.record_event(
        db,
        "policy_created",
        actor=user,
        detail={"policyId": document.id, "title": document.title},
    )
    db.commit()
    return policy_out(document)


@router.post(
    "/upload", response_model=PolicyOut, status_code=status.HTTP_201_CREATED
)
async def upload_policy(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require("policy.manage")),
) -> PolicyOut:
    """Upload a .txt or .md clause; the title defaults to the filename."""
    name = file.filename or "policy.txt"
    suffix = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if suffix not in ALLOWED_UPLOAD_SUFFIXES:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "Only .txt and .md files can be uploaded.",
        )
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"The file exceeds {MAX_UPLOAD_BYTES // 1000} kB.",
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "The file must be UTF-8 encoded text."
        ) from None
    if not text.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The file is empty.")

    document = PolicyDocument(
        title=(title or name.rsplit(".", 1)[0]).strip()[:300],
        text=text.strip(),
        version=1,
        updated_by_id=user.id,
    )
    db.add(document)
    db.flush()
    _snapshot(db, document, f"Uploaded from {name}.", user)
    case_service.record_event(
        db,
        "policy_created",
        actor=user,
        detail={"policyId": document.id, "title": document.title, "source": name},
    )
    db.commit()
    return policy_out(document)


@router.put("/{policy_id}", response_model=PolicyOut)
def update_policy(
    policy_id: str,
    payload: PolicyUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require("policy.manage")),
) -> PolicyOut:
    document = _load(db, policy_id)
    changed = False
    if payload.title is not None and payload.title.strip() != document.title:
        document.title = payload.title.strip()
        changed = True
    if payload.text is not None and payload.text.strip() != document.text:
        document.text = payload.text.strip()
        changed = True
    if payload.isActive is not None and payload.isActive != document.is_active:
        document.is_active = payload.isActive
        changed = True

    if changed:
        document.version += 1
        document.updated_by_id = user.id
        db.flush()
        _snapshot(db, document, payload.changeNote, user)
        case_service.record_event(
            db,
            "policy_updated",
            actor=user,
            detail={
                "policyId": document.id,
                "title": document.title,
                "version": document.version,
                "note": payload.changeNote,
            },
        )
    db.commit()
    return policy_out(document)


@router.delete("/{policy_id}", status_code=status.HTTP_200_OK)
def retire_policy(
    policy_id: str,
    hard: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(require("policy.manage")),
) -> dict:
    """Retire a clause.

    The default is a soft retire: the document stops being offered to the
    analyzer but its text stays readable, so an old citation can still be
    traced. A hard delete is available but breaks that trail.
    """
    document = _load(db, policy_id)
    title = document.title
    if hard:
        db.delete(document)
        action = "policy_deleted"
    else:
        document.is_active = False
        document.version += 1
        document.updated_by_id = user.id
        db.flush()
        _snapshot(db, document, "Retired.", user)
        action = "policy_retired"
    case_service.record_event(
        db, action, actor=user, detail={"policyId": policy_id, "title": title}
    )
    db.commit()
    return {"ok": True, "action": action}


@router.get("/{policy_id}/revisions", response_model=list[PolicyRevisionOut])
def revisions(
    policy_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require("policy.view")),
) -> list[PolicyRevisionOut]:
    document = _load(db, policy_id)
    return [policy_revision_out(rev) for rev in document.revisions]
