"""Analyzer contract shared by every backend.

The product outline pins the AI call to one JSON object with a fixed shape.
That shape is modelled here as AnalysisResult, and every analyzer — the
offline rule engine or a real LLM — has to produce it or raise AnalyzerError
with one of the documented error codes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

# Error codes from the product outline, plus the ones a server-side build adds.
ERROR_MESSAGES: dict[str, str] = {
    # From the original browser capability.
    "not_granted": "The AI capability has not been granted for this workspace. Ask an administrator to enable it.",
    "rate_limited": "The AI service is rate limited right now. Wait a moment and analyze again.",
    "invalid_json": "The AI returned something that is not valid JSON. Re-run the analysis; if it repeats, shorten the complaint text.",
    "prompt_too_large": "The complaint plus the policy library is too large for one request. Trim the policy library or shorten the complaint.",
    "refused": "The AI declined to analyze this complaint. Handle it manually and log the reason.",
    "empty_completion": "The AI returned an empty response. Re-run the analysis.",
    "upstream_error": "The AI provider returned an error. Re-run the analysis; if it repeats, raise an incident.",
    "session_expired": "The AI session expired. Sign in again and retry.",
    "sampling_disabled": "AI sampling is switched off for this deployment. Cases must be triaged manually.",
    "not_declared": "This deployment did not declare the AI capability it is trying to use.",
    "capability_disabled": "The AI capability is present but disabled in configuration.",
    "capability_removed": "The AI capability has been removed from this deployment.",
    # Server-side additions.
    "not_configured": "The selected analyzer is not configured. Set an API key or switch back to the local rule engine.",
    "network_disabled": "Outbound network calls are disabled in this environment, so the remote analyzer cannot run. Use the local rule engine.",
    "timeout": "The analysis timed out. Re-run it; if it repeats, raise an incident.",
    "cancelled": "The analysis was cancelled before it finished.",
    "schema_mismatch": "The AI response was valid JSON but did not match the required case schema.",
    "unknown": "The analysis failed for an unrecognised reason. Check the service log.",
}

VALID_CATEGORIES = {
    "adverse_reaction",
    "product_quality",
    "packaging_labelling",
    "falsified_product",
    "availability_supply",
    "order_delivery",
    "data_protection",
    "other",
}

VALID_FLAGS = {
    "data_protection",
    "adverse_event",
    "falsified_suspected",
    "quality_defect",
    "cold_chain_breach",
    "medical_advice_sought",
    "vulnerable_customer",
    "legal_threat",
    "repeat_complaint",
    "media_or_regulator_mention",
}

MAX_EXCERPT_WORDS = 25
NO_POLICY_MATCH = "No matching policy on file"


class AnalyzerError(Exception):
    """Raised with a documented code so the UI can show a human message."""

    def __init__(self, code: str, detail: str | None = None) -> None:
        self.code = code if code in ERROR_MESSAGES else "unknown"
        self.detail = detail
        super().__init__(f"{self.code}: {detail or ERROR_MESSAGES[self.code]}")

    @property
    def human_message(self) -> str:
        return ERROR_MESSAGES[self.code]


@dataclass
class PolicyDoc:
    """A policy library entry as handed to an analyzer."""

    id: str
    title: str
    text: str


@dataclass
class AnalysisRequest:
    complaint_text: str
    language: str = "bg"
    policies: list[PolicyDoc] = field(default_factory=list)
    complainant_email: str | None = None
    complainant_name: str | None = None
    case_reference: str | None = None
    channel: str = "web_form"


@dataclass
class AnalysisResult:
    """The single JSON object every analyzer must produce."""

    category: str
    severity: str
    regulatory_flags: list[str]
    routing: str
    cited_policy_title: str
    cited_policy_excerpt: str
    internal_summary: str
    customer_draft: str | None
    handoff_note: str | None
    # An ordered plan for the handler: each step carries a short imperative
    # title, a paragraph of reasoning, and an optional checklist. Present on
    # every case — on a drafted one it is the reviewer's pre-approval work.
    handling_plan: list[dict] = field(default_factory=list)
    # A starting point the handler can adapt, offered on cases routed to a
    # human where no approvable draft exists. Deliberately NOT customer_draft:
    # nothing here can reach the approve-and-send path.
    suggested_reply: str | None = None
    confidence: float = 1.0
    cited_policy_id: str | None = None
    # ISO 639-1 code the customer wrote in, when the engine can tell. The reply
    # is drafted in this language rather than in a configured default.
    detected_language: str | None = None
    analyzer_name: str = "unknown"
    analyzer_model: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "severity": self.severity,
            "regulatoryFlags": self.regulatory_flags,
            "routing": self.routing,
            "citedPolicyTitle": self.cited_policy_title,
            "citedPolicyExcerpt": self.cited_policy_excerpt,
            "internalSummary": self.internal_summary,
            "customerDraft": self.customer_draft,
            "handoffNote": self.handoff_note,
            "handlingPlan": self.handling_plan,
            "suggestedReply": self.suggested_reply,
            "confidence": self.confidence,
            "detectedLanguage": self.detected_language,
        }


#: Upper bounds so a runaway response cannot flood the reviewer's screen.
MAX_PLAN_STEPS = 7
MAX_STEP_TITLE_CHARS = 140
MAX_STEP_DETAIL_CHARS = 1500
MAX_CHECKLIST_ITEMS = 10
MAX_CHECKLIST_CHARS = 300


#: Cues for the flags the rulebook forces to a human. Deliberately narrow:
#: this is a safety net over whatever the model reported, not a classifier.
#: Catching a case the model missed costs a human an hour; missing one costs
#: far more -- for an adverse event, a missed regulatory reporting clock.
#:
#: The adverse-event cues include what pharmacovigilance calls special
#: situations -- lack of effect, overdose, medication errors, exposure in
#: pregnancy or breastfeeding, a child taking the product -- because those are
#: reportable even when nobody was harmed.
SENSITIVE_CUES: dict[str, tuple[str, ...]] = {
    "data_protection": (
        "лични данни", "личните ми данни", "gdpr", "орзд", "заличаване",
        "изтриване на данни", "изтриете данните", "достъп до данните",
        "субект на данни", "оттеглям съгласието", "правото да бъда забравен",
        "personal data", "my data", "data subject", "right to erasure",
        "right to be forgotten", "delete my data", "erase my data",
        "access request", "withdraw my consent", "dsar", "data protection",
    ),
    "adverse_event": (
        "нежелана реакция", "нежелани реакции", "страничен ефект",
        "странични ефекти", "алергичн", "алергия", "обрив", "сърбеж",
        "подуване", "подуха", "отток", "задух", "повръщ", "повърна", "гадене",
        "виене на свят", "световъртеж", "сърцебиене", "припад",
        "загуба на съзнание", "бърза помощ", "спешна помощ", "хоспитализ",
        "болница", "предозир", "погълна", "глътна", "по погрешка",
        "двойна доза", "не действа", "не подейства", "липса на ефект",
        "няма ефект", "бременна", "бременност", "кърмя", "кърмене",
        "side effect", "adverse", "allerg", " rash", "swelling",
        "short of breath", "vomit", "nausea", "dizz", "palpitation",
        "fainted", "hospital", "ambulance", "emergency room", "overdose",
        "swallowed", "double dose", "did not work", "didn't work",
        "no effect", "pregnan", "breastfeed",
    ),
    "falsified_suspected": (
        "фалшив", "фалшифицир", "менте", "имитация", "не е оригинал",
        "неоригинал", "подправен", "защитна лепенка", "защитната лепенка",
        "уникален идентификатор",
        "counterfeit", "falsified", "fake medicine", "fake pills",
        "not genuine", "tamper", "seal was broken", "broken seal",
    ),
}


def detect_sensitive_flags(complaint_text: str) -> set[str]:
    """Flags worth forcing a human on, found in the complaint itself.

    Runs regardless of which engine produced the result, so a model that
    overlooked an erasure request, an adverse event or a suspected falsified
    medicine cannot route the case to an automatic draft.
    """
    lowered = " ".join((complaint_text or "").lower().split())
    return {
        flag
        for flag, cues in SENSITIVE_CUES.items()
        if any(cue in lowered for cue in cues)
    }


def _trim(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


def _clean_plan(steps: list[dict] | None) -> list[dict]:
    """Drop malformed steps, trim the rest, and cap the size of the whole plan.

    A step is only useful with both a title and a reason, so anything missing
    either is discarded rather than rendered as an empty bullet.
    """
    cleaned: list[dict] = []
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        title = _trim(step.get("title"), MAX_STEP_TITLE_CHARS)
        detail = _trim(step.get("detail"), MAX_STEP_DETAIL_CHARS)
        if not title or not detail:
            continue
        checklist = [
            item
            for item in (
                _trim(entry, MAX_CHECKLIST_CHARS)
                for entry in (step.get("checklist") or [])
            )
            if item
        ][:MAX_CHECKLIST_ITEMS]
        cleaned.append({"title": title, "detail": detail, "checklist": checklist})
        if len(cleaned) == MAX_PLAN_STEPS:
            break
    return cleaned


def validate_result(
    result: AnalysisResult,
    policies: list[PolicyDoc],
    complaint_text: str = "",
) -> AnalysisResult:
    """Enforce the grounding contract before anything reaches a reviewer.

    A fabricated citation is the failure mode the outline calls out by name,
    so a title that is not in the library is downgraded to the explicit
    no-match string rather than shown to a human as if it were real.
    """
    if result.category not in VALID_CATEGORIES:
        raise AnalyzerError("schema_mismatch", f"unknown category {result.category!r}")
    if result.severity not in {"low", "medium", "high"}:
        raise AnalyzerError("schema_mismatch", f"unknown severity {result.severity!r}")
    if result.routing not in {"auto_draft", "human_required"}:
        raise AnalyzerError("schema_mismatch", f"unknown routing {result.routing!r}")

    result.regulatory_flags = [f for f in result.regulatory_flags if f in VALID_FLAGS]
    result.handling_plan = _clean_plan(result.handling_plan)
    # Structured outputs reject numeric bounds in the schema, so the 0..1 range
    # is enforced here instead of being declared there.
    try:
        result.confidence = min(1.0, max(0.0, float(result.confidence)))
    except (TypeError, ValueError):
        result.confidence = 0.0

    titles = {p.title: p for p in policies}
    if result.cited_policy_title != NO_POLICY_MATCH:
        matched = titles.get(result.cited_policy_title)
        if matched is None:
            result.cited_policy_title = NO_POLICY_MATCH
            result.cited_policy_excerpt = ""
            result.cited_policy_id = None
            result.confidence = min(result.confidence, 0.4)
        else:
            result.cited_policy_id = matched.id
            excerpt = " ".join(result.cited_policy_excerpt.split())
            words = excerpt.split(" ")
            if len(words) > MAX_EXCERPT_WORDS:
                excerpt = " ".join(words[:MAX_EXCERPT_WORDS]) + "…"
            # An excerpt that is not actually in the document is fabrication.
            probe = excerpt.rstrip("…").strip()
            if probe and probe.lower() not in " ".join(matched.text.split()).lower():
                result.cited_policy_excerpt = ""
                result.confidence = min(result.confidence, 0.4)
            else:
                result.cited_policy_excerpt = excerpt

    # --- the forced-human rule, enforced here rather than trusted ----------
    #
    # Routing arrives from the model, and the prompt tells it to send these
    # cases to a person. Leaving it at that makes a stated safety guarantee
    # depend on how well the model follows instructions, which is exactly the
    # thing that varies between models. So the rulebook's rule is applied to
    # the result, over flags the model reported *and* flags found in the
    # complaint itself.
    from ...rules import get_rulebook

    rulebook = get_rulebook()
    detected = detect_sensitive_flags(complaint_text)
    if detected:
        result.regulatory_flags = sorted(set(result.regulatory_flags) | detected)

    # The deadline follows the category, so an adverse event filed under
    # "packaging" or "other" would run on a 30-day clock instead of the
    # pharmacovigilance one. Where the rulebook ties a flag to a category, the
    # flag wins, whatever the engine chose.
    for flag in sorted(set(result.regulatory_flags)):
        target = rulebook.category_by_flag.get(flag)
        if target and result.category != target and target in VALID_CATEGORIES:
            note = (
                f"Category changed from {result.category} to {target} "
                f"automatically: the {flag} flag decides the deadline."
            )
            result.handoff_note = (
                f"{note}\n\n{result.handoff_note}"
                if (result.handoff_note or "").strip()
                else note
            )
            result.category = target
            ladder = ["low", "medium", "high"]
            floor = rulebook.category(target).default_severity
            if ladder.index(result.severity) < ladder.index(floor):
                result.severity = floor
            break

    forced = set(result.regulatory_flags) & rulebook.forced_human_flags
    if forced and result.routing != "human_required":
        result.routing = "human_required"
        result.customer_draft = None
        result.confidence = min(result.confidence, 0.5)
        reason = ", ".join(sorted(forced))
        note = (
            f"Routed to a person automatically: {reason}. "
            "This category may not be answered with a generated draft."
        )
        # Keep whatever the model wrote, but lead with why it was overridden.
        result.handoff_note = (
            f"{note}\n\n{result.handoff_note}"
            if (result.handoff_note or "").strip()
            else note
        )

    if result.routing == "auto_draft" and not (result.customer_draft or "").strip():
        raise AnalyzerError("schema_mismatch", "auto_draft without a customer draft")
    if result.routing == "human_required":
        result.customer_draft = None
        if not (result.handoff_note or "").strip():
            # A missing note is not worth failing the whole analysis over; the
            # case still has to reach a person.
            result.handoff_note = (
                "Routed to a person. The analyzer gave no reason, so treat the "
                "classification as unverified."
            )

    return result


class Analyzer(Protocol):
    name: str

    def analyze(self, request: AnalysisRequest) -> AnalysisResult: ...
