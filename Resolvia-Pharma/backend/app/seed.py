"""First-run seeding: demo users and the default policy clauses.

Idempotent — safe to call on every start.
"""

from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import settings
from .models import PolicyDocument, PolicyRevision, Role, User
from .security import hash_password
from .seed_data import DEFAULT_POLICIES

log = logging.getLogger(__name__)

DEMO_USERS: list[tuple[str, str, Role]] = [
    ("agent@resolvia.invalid", "Ани Георгиева (рекламации)", Role.agent),
    ("compliance@resolvia.invalid", "Петър Илиев (QA / compliance)", Role.compliance),
    ("dpo@resolvia.invalid", "Мария Стоянова (DPO)", Role.dpo),
    ("admin@resolvia.invalid", "System Administrator", Role.admin),
]


def seed_users(db: Session) -> int:
    if not settings.seed_demo_users:
        return 0
    created = 0
    for email, name, role in DEMO_USERS:
        exists = db.execute(
            select(User.id).where(User.email == email).limit(1)
        ).first()
        if exists:
            continue
        db.add(
            User(
                email=email,
                full_name=name,
                role=role,
                password_hash=hash_password(settings.seed_demo_password),
            )
        )
        created += 1
    if created:
        db.flush()
        log.info("seeded %d demo users", created)
    return created


def seed_policies(db: Session) -> int:
    total = db.execute(select(func.count(PolicyDocument.id))).scalar_one()
    if total:
        return 0
    for entry in DEFAULT_POLICIES:
        document = PolicyDocument(title=entry["title"], text=entry["text"], version=1)
        db.add(document)
        db.flush()
        db.add(
            PolicyRevision(
                document_id=document.id,
                version=1,
                title=document.title,
                text=document.text,
                change_note="Seeded default clause.",
            )
        )
    db.flush()
    log.info("seeded %d default policy documents", len(DEFAULT_POLICIES))
    return len(DEFAULT_POLICIES)


def run(db: Session) -> dict[str, int]:
    result = {"users": seed_users(db), "policies": seed_policies(db)}
    db.commit()
    return result
