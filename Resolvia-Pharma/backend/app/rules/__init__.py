"""Configurable regulatory rule engine.

Deadlines, categories and escalation bodies live in regulatory_rules.json
rather than in code, so they can be corrected when the law or an internal SLA
changes without shipping a new build (implementation priority #6 in the
product outline).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

RULES_PATH = Path(__file__).resolve().parent / "regulatory_rules.json"

Severity = Literal["low", "medium", "high"]
DayBasis = Literal["calendar", "business"]


@dataclass(frozen=True)
class CategoryRule:
    key: str
    label_en: str
    label_bg: str
    family: str
    default_severity: Severity

    def label(self, language: str) -> str:
        return self.label_bg if language == "bg" else self.label_en


@dataclass(frozen=True)
class DeadlineRule:
    family: str
    deadline_days: int
    day_basis: DayBasis
    escalation_body: str
    escalation_body_bg: str
    customer_escalatable: bool
    applicable_law_en: str
    applicable_law_bg: str
    secondary_ceiling_days: int | None
    secondary_ceiling_basis: DayBasis | None
    secondary_note_en: str | None
    secondary_note_bg: str | None

    def applicable_law(self, language: str) -> str:
        return self.applicable_law_bg if language == "bg" else self.applicable_law_en

    def escalation(self, language: str) -> str:
        return self.escalation_body_bg if language == "bg" else self.escalation_body


@dataclass(frozen=True)
class SlaComputation:
    """Everything the UI needs to render the SLA box for one case."""

    received_at: datetime
    deadline_date: date
    deadline_days: int
    day_basis: DayBasis
    days_remaining: int
    urgency: str
    escalation_body: str
    customer_escalatable: bool
    applicable_law: str
    secondary_ceiling_date: date | None
    secondary_note: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "deadlineDate": self.deadline_date.isoformat(),
            "deadlineDays": self.deadline_days,
            "dayBasis": self.day_basis,
            "daysRemaining": self.days_remaining,
            "urgency": self.urgency,
            "escalationBody": self.escalation_body,
            "customerEscalatable": self.customer_escalatable,
            "applicableLaw": self.applicable_law,
            "secondaryCeilingDate": (
                self.secondary_ceiling_date.isoformat()
                if self.secondary_ceiling_date
                else None
            ),
            "secondaryNote": self.secondary_note,
        }


class RuleBook:
    """Parsed view over regulatory_rules.json."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self.raw = raw
        self.version: str = raw["version"]
        self.disclaimer: str = raw["disclaimer"]
        self.case_id_format: str = raw["case_id_format"]
        self.critical_days: int = raw["urgency_thresholds"]["critical_days"]
        self.warning_days: int = raw["urgency_thresholds"]["warning_days"]
        self.categories: dict[str, CategoryRule] = {
            item["key"]: CategoryRule(
                key=item["key"],
                label_en=item["label_en"],
                label_bg=item["label_bg"],
                family=item["family"],
                default_severity=item["default_severity"],
            )
            for item in raw["categories"]
        }
        self.deadline_rules: dict[str, DeadlineRule] = {
            item["family"]: DeadlineRule(
                family=item["family"],
                deadline_days=item["deadline_days"],
                day_basis=item["day_basis"],
                escalation_body=item["escalation_body"],
                escalation_body_bg=item["escalation_body_bg"],
                customer_escalatable=item["customer_escalatable"],
                applicable_law_en=item["applicable_law_en"],
                applicable_law_bg=item["applicable_law_bg"],
                secondary_ceiling_days=item.get("secondary_ceiling_days"),
                secondary_ceiling_basis=item.get("secondary_ceiling_basis"),
                secondary_note_en=item.get("secondary_note_en"),
                secondary_note_bg=item.get("secondary_note_bg"),
            )
            for item in raw["deadline_rules"]
        }
        self.forced_human_flags: set[str] = set(raw["forced_human_review"]["flags"])
        self.forced_human_reason_en: str = raw["forced_human_review"]["reason_en"]
        self.forced_human_reason_bg: str = raw["forced_human_review"]["reason_bg"]
        # A flag that, once raised, decides the category and so the deadline.
        self.category_by_flag: dict[str, str] = dict(
            raw.get("category_by_flag", {})
        )
        self.holidays: set[date] = {
            date.fromisoformat(value) for value in raw["business_day_holidays_bg"]
        }

    # -- lookups ----------------------------------------------------------

    def category(self, key: str) -> CategoryRule:
        return self.categories.get(key) or self.categories["other"]

    def family_of(self, category_key: str) -> str:
        return self.category(category_key).family

    def deadline_rule_for(self, category_key: str) -> DeadlineRule:
        return self.deadline_rules[self.family_of(category_key)]

    def forced_human_reason(self, language: str) -> str:
        return (
            self.forced_human_reason_bg
            if language == "bg"
            else self.forced_human_reason_en
        )

    # -- date maths -------------------------------------------------------

    def is_business_day(self, day: date) -> bool:
        return day.weekday() < 5 and day not in self.holidays

    def add_days(self, start: date, days: int, basis: DayBasis) -> date:
        if basis == "calendar":
            return start + timedelta(days=days)
        cursor = start
        remaining = days
        while remaining > 0:
            cursor += timedelta(days=1)
            if self.is_business_day(cursor):
                remaining -= 1
        return cursor

    def urgency_for(self, days_remaining: int) -> str:
        if days_remaining < 0:
            return "breached"
        if days_remaining <= self.critical_days:
            return "critical"
        if days_remaining <= self.warning_days:
            return "warning"
        return "good"

    def compute_sla(
        self,
        category_key: str,
        received_at: datetime,
        language: str = "bg",
        now: datetime | None = None,
    ) -> SlaComputation:
        rule = self.deadline_rule_for(category_key)
        now = now or datetime.now(timezone.utc)
        received_day = received_at.date()
        deadline = self.add_days(received_day, rule.deadline_days, rule.day_basis)
        days_remaining = (deadline - now.date()).days

        ceiling_date: date | None = None
        secondary_note: str | None = None
        if rule.secondary_ceiling_days:
            ceiling_date = self.add_days(
                received_day,
                rule.secondary_ceiling_days,
                rule.secondary_ceiling_basis or "business",
            )
            template = (
                rule.secondary_note_bg if language == "bg" else rule.secondary_note_en
            )
            if template:
                secondary_note = template.format(
                    date=ceiling_date.isoformat(), days=rule.secondary_ceiling_days
                )

        return SlaComputation(
            received_at=received_at,
            deadline_date=deadline,
            deadline_days=rule.deadline_days,
            day_basis=rule.day_basis,
            days_remaining=days_remaining,
            urgency=self.urgency_for(days_remaining),
            escalation_body=rule.escalation(language),
            customer_escalatable=rule.customer_escalatable,
            applicable_law=rule.applicable_law(language),
            secondary_ceiling_date=ceiling_date,
            secondary_note=secondary_note,
        )

    def as_public_dict(self) -> dict[str, Any]:
        """Shape handed to the Svelte UI so chips and labels stay in sync."""
        return {
            "version": self.version,
            "disclaimer": self.disclaimer,
            "urgencyThresholds": {
                "criticalDays": self.critical_days,
                "warningDays": self.warning_days,
            },
            "categories": [
                {
                    "key": c.key,
                    "labelEn": c.label_en,
                    "labelBg": c.label_bg,
                    "family": c.family,
                    "defaultSeverity": c.default_severity,
                }
                for c in self.categories.values()
            ],
            "deadlineRules": [
                {
                    "family": r.family,
                    "deadlineDays": r.deadline_days,
                    "dayBasis": r.day_basis,
                    "escalationBody": r.escalation_body,
                    "escalationBodyBg": r.escalation_body_bg,
                    "customerEscalatable": r.customer_escalatable,
                    "applicableLawEn": r.applicable_law_en,
                    "applicableLawBg": r.applicable_law_bg,
                    "secondaryCeilingDays": r.secondary_ceiling_days,
                }
                for r in self.deadline_rules.values()
            ],
            "forcedHumanFlags": sorted(self.forced_human_flags),
        }


@lru_cache(maxsize=1)
def get_rulebook() -> RuleBook:
    with RULES_PATH.open(encoding="utf-8") as handle:
        return RuleBook(json.load(handle))


def reload_rulebook() -> RuleBook:
    """Drop the cache so an edited rules file is picked up without a restart."""
    get_rulebook.cache_clear()
    return get_rulebook()
