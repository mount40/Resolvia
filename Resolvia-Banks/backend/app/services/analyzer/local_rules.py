"""Offline, deterministic analyzer.

This is the default engine. It makes no network calls of any kind, which is
what lets the whole demo run on an isolated machine, and it is deterministic,
which makes the routing gate testable. A real deployment swaps it for
AnthropicAnalyzer by setting RESOLVIA_ANALYZER=anthropic.

The classification is keyword scoring over Bulgarian and English cues. It is
intentionally conservative: whenever the signal is weak, or a data-protection
or fraud cue appears, the case is pushed to a human instead of being drafted.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from ...rules import get_rulebook
from .base import (
    NO_POLICY_MATCH,
    AnalysisRequest,
    AnalysisResult,
    PolicyDoc,
)

# --------------------------------------------------------------------------
# Lexicons. Weight 2 for cues that are close to decisive, 1 for supporting.
# --------------------------------------------------------------------------

CATEGORY_CUES: dict[str, list[tuple[str, int]]] = {
    "unauthorized_transaction": [
        ("неразрешен", 3), ("неоторизиран", 3), ("не съм правил", 3),
        ("не съм извършвал", 3), ("не разпознавам", 2), ("оспорв", 2),
        ("чужда трансакция", 3), ("непозната трансакция", 3), ("теглене", 1),
        ("картата ми", 1), ("транзакци", 1), ("трансакци", 1),
        ("unauthorized", 3), ("unauthorised", 3), ("did not make", 3),
        ("didn't make", 3), ("disputed transaction", 3), ("chargeback", 3),
        ("do not recognise", 2), ("do not recognize", 2),
    ],
    "payment_delay": [
        ("забав", 3), ("не е постъпил", 3), ("не пристигна", 3),
        ("не е получен", 2), ("превод", 2), ("неуспешно плащане", 3),
        ("не е изпълнен", 2), ("виси", 1), ("обработва се от", 1),
        ("delay", 3), ("delayed", 3), ("not arrived", 3), ("never arrived", 3),
        ("still pending", 2), ("failed payment", 3), ("transfer", 1),
        ("did not go through", 3),
    ],
    "fee_dispute": [
        ("такса", 3), ("такси", 3), ("комисион", 3), ("удържан", 2),
        ("начислен", 2), ("поддръжка на сметка", 3), ("оскъпяване", 2),
        ("fee", 3), ("fees", 3), ("commission", 2), ("charged me", 3),
        ("maintenance charge", 3), ("overcharged", 3),
    ],
    "mis_selling": [
        ("кредит", 2), ("лихв", 2), ("договор", 2), ("анекс", 2),
        ("не ми обясниха", 3), ("подведен", 3), ("заблуден", 3),
        ("застраховка", 2), ("гпр", 3), ("условия по кредита", 3),
        ("loan", 2), ("interest rate", 2), ("mis-sold", 3), ("misold", 3),
        ("misled", 3), ("was not explained", 3), ("hidden terms", 3),
        ("insurance was added", 3),
    ],
    "data_protection": [
        ("лични данни", 3), ("gdpr", 3), ("орзд", 3), ("заличаване", 3),
        ("изтриване на данни", 3), ("достъп до данните", 3),
        ("субект на данни", 3), ("оттеглям съгласието", 3),
        ("правото да бъда забравен", 3), ("обработва данните ми", 3),
        ("personal data", 3), ("data subject", 3), ("right to erasure", 3),
        ("right to be forgotten", 3), ("delete my data", 3),
        ("access request", 3), ("withdraw my consent", 3), ("dsar", 3),
    ],
    "fraud_security": [
        ("измам", 3), ("фишинг", 3), ("източиха", 3), ("хакна", 3),
        ("скимиран", 3), ("открадна", 3), ("подправен", 2),
        ("разкрих данните си", 3), ("фалшив имейл", 3), ("фалшив sms", 3),
        ("fraud", 3), ("phishing", 3), ("scam", 3), ("stolen", 3),
        ("compromised", 3), ("hacked", 3), ("skimmed", 3),
        ("fake sms", 3), ("fake email", 3),
    ],
}

SEVERITY_ESCALATORS: list[tuple[str, int]] = [
    ("спешно", 1), ("незабавно", 1), ("urgent", 1), ("immediately", 1),
    ("адвокат", 2), ("съд", 2), ("иск", 1), ("lawyer", 2), ("court", 2),
    ("sue", 2), ("кзп", 2), ("бнб", 2), ("регулатор", 2), ("regulator", 2),
    ("медии", 2), ("телевизия", 2), ("media", 2), ("press", 1),
    ("заплаха", 1), ("не мога да платя", 1), ("останах без", 1),
]

VULNERABILITY_CUES = [
    "пенсионер", "пенсия", "инвалид", "тежко болен", "онкоболен",
    "самотен родител", "безработен",
    "pensioner", "disabled", "terminally ill", "single parent", "unemployed",
]

LEGAL_THREAT_CUES = ["адвокат", "съд", "правни действия", "lawyer", "court", "sue", "legal action"]

REGULATOR_CUES = ["кзп", "бнб", "регулатор", "медии", "телевизия", "regulator", "media", "press", "ombudsman", "омбудсман"]

REPEAT_CUES = ["отново", "за втори път", "за трети път", "пак ви пиша", "already complained", "again", "second time", "third time"]

AMOUNT_RE = re.compile(
    r"(\d[\d\s.,]{0,12}\d|\d)\s*(лв\.?|лева|bgn|eur|евро|€)", re.IGNORECASE
)

# Terms that carry no retrieval signal when matching the policy library.
STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "have", "from", "your", "you",
    "was", "were", "not", "but", "все", "като", "което", "този", "тази", "това",
    "съм", "бях", "след", "преди", "много", "моля", "здравейте", "уважаеми",
    "госпожо", "господине", "поздрави", "благодаря", "искам", "бих", "имам",
    "няма", "може", "може", "трябва", "защото", "който", "която", "както",
}

SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+|\n+")


def _normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).lower()
    return re.sub(r"\s+", " ", folded)


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[0-9a-zA-Zа-яА-ЯёЁ]{4,}", _normalize(text))
    return {w for w in words if w not in STOPWORDS}


@dataclass
class _PolicyMatch:
    doc: PolicyDoc
    excerpt: str
    score: float


class LocalRulesAnalyzer:
    """Keyword-scored triage with verbatim policy grounding."""

    name = "local_rules"

    def __init__(self, confidence_floor: float = 0.55) -> None:
        self.confidence_floor = confidence_floor

    # -- public API -------------------------------------------------------

    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        rulebook = get_rulebook()
        text = _normalize(request.complaint_text)
        language = "bg" if request.language == "bg" else "en"

        scores = self._score_categories(text)
        category, confidence = self._pick_category(scores, text)
        flags = self._flags(text, category, rulebook.family_of(category))
        severity = self._severity(category, text, flags, rulebook)
        match = self._match_policy(request.policies, text, category)

        if match is None:
            confidence = min(confidence, 0.5)

        forced = bool(set(flags) & rulebook.forced_human_flags)
        routing = (
            "human_required"
            if forced or confidence < self.confidence_floor
            else "auto_draft"
        )

        summary = self._internal_summary(
            request, category, severity, flags, match, confidence, language
        )

        if routing == "human_required":
            handoff = self._handoff_note(
                category, flags, forced, confidence, rulebook, language
            )
            draft = None
        else:
            handoff = None
            draft = self._customer_draft(request, category, match, language)

        return AnalysisResult(
            category=category,
            severity=severity,
            regulatory_flags=flags,
            routing=routing,
            handling_plan=self._handling_plan(
                request, category, flags, match, confidence, language
            ),
            cited_policy_title=match.doc.title if match else NO_POLICY_MATCH,
            cited_policy_excerpt=match.excerpt if match else "",
            cited_policy_id=match.doc.id if match else None,
            internal_summary=summary,
            customer_draft=draft,
            handoff_note=handoff,
            confidence=round(confidence, 2),
            analyzer_name=self.name,
            analyzer_model="keyword-rules/1.0",
        )

    # -- classification ---------------------------------------------------

    def _score_categories(self, text: str) -> dict[str, int]:
        return {
            key: sum(weight for cue, weight in cues if cue in text)
            for key, cues in CATEGORY_CUES.items()
        }

    def _pick_category(self, scores: dict[str, int], text: str) -> tuple[str, float]:
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        top_key, top_score = ranked[0]
        runner_score = ranked[1][1] if len(ranked) > 1 else 0

        if top_score == 0:
            return "other", 0.3

        # Misrouting a data-protection or fraud case is the expensive error,
        # so any credible signal there wins even without the highest score.
        for sensitive in ("data_protection", "fraud_security"):
            if scores[sensitive] >= 3 and scores[sensitive] >= top_score - 2:
                top_key, top_score = sensitive, scores[sensitive]
                runner_score = max(
                    v for k, v in scores.items() if k != sensitive
                )
                break

        margin = top_score - runner_score
        confidence = 0.45 + min(top_score, 9) * 0.04 + min(margin, 6) * 0.045
        if len(text) < 60:
            confidence -= 0.15
        return top_key, max(0.05, min(confidence, 0.95))

    def _flags(self, text: str, category: str, family: str) -> list[str]:
        flags: list[str] = []
        if category == "data_protection" or any(
            cue in text for cue, _ in CATEGORY_CUES["data_protection"] if len(cue) > 4
        ):
            flags.append("data_protection")
        if category == "fraud_security" or any(
            cue in text for cue, w in CATEGORY_CUES["fraud_security"] if w == 3
        ):
            flags.append("fraud_suspected")
        if family == "payment":
            flags.extend(["payment_dispute", "psd2_scope"])
        if any(cue in text for cue in VULNERABILITY_CUES):
            flags.append("vulnerable_customer")
        if any(cue in text for cue in LEGAL_THREAT_CUES):
            flags.append("legal_threat")
        if any(cue in text for cue in REGULATOR_CUES):
            flags.append("media_or_regulator_mention")
        if any(cue in text for cue in REPEAT_CUES):
            flags.append("repeat_complaint")
        # dict.fromkeys keeps first-seen order while de-duplicating.
        return list(dict.fromkeys(flags))

    def _severity(self, category: str, text: str, flags: list[str], rulebook) -> str:
        ladder = ["low", "medium", "high"]
        level = ladder.index(rulebook.category(category).default_severity)
        bump = sum(weight for cue, weight in SEVERITY_ESCALATORS if cue in text)
        if "vulnerable_customer" in flags:
            bump += 1
        if "fraud_suspected" in flags:
            bump += 2
        amount = self._largest_amount(text)
        if amount is not None and amount >= 5000:
            bump += 2
        elif amount is not None and amount >= 1000:
            bump += 1
        # Two supporting cues, not one, are needed to move a whole level.
        level = min(len(ladder) - 1, level + bump // 2)
        return ladder[level]

    @staticmethod
    def _largest_amount(text: str) -> float | None:
        values: list[float] = []
        for raw, _currency in AMOUNT_RE.findall(text):
            cleaned = raw.replace(" ", "")
            # Treat the last separator as the decimal point when it looks like one.
            if "," in cleaned and "." in cleaned:
                cleaned = cleaned.replace(".", "").replace(",", ".")
            elif cleaned.count(",") == 1 and len(cleaned.split(",")[1]) <= 2:
                cleaned = cleaned.replace(",", ".")
            else:
                cleaned = cleaned.replace(",", "").replace(".", "")
            try:
                values.append(float(cleaned))
            except ValueError:
                continue
        return max(values) if values else None

    # -- policy grounding -------------------------------------------------

    def _match_policy(
        self, policies: list[PolicyDoc], text: str, category: str
    ) -> _PolicyMatch | None:
        if not policies:
            return None

        complaint_tokens = _tokens(text)
        # "other" is a real category but has no lexicon of its own, so there
        # are no category cues to weight the retrieval with -- fall back to
        # plain token overlap rather than raising.
        category_tokens = {
            cue
            for cue, weight in CATEGORY_CUES.get(category, ())
            if weight == 3 and len(cue) > 4
        }

        best: _PolicyMatch | None = None
        for doc in policies:
            title_tokens = _tokens(doc.title)
            body_tokens = _tokens(doc.text)
            overlap = len(complaint_tokens & body_tokens)
            title_overlap = len(complaint_tokens & title_tokens)
            normalized_doc = _normalize(f"{doc.title} {doc.text}")
            category_hits = sum(1 for cue in category_tokens if cue in normalized_doc)

            score = overlap + title_overlap * 3 + category_hits * 4
            if score <= 2:
                continue
            excerpt = self._best_excerpt(doc.text, complaint_tokens, category_tokens)
            if not excerpt:
                continue
            if best is None or score > best.score:
                best = _PolicyMatch(doc=doc, excerpt=excerpt, score=score)
        return best

    @staticmethod
    def _best_excerpt(
        policy_text: str, complaint_tokens: set[str], category_tokens: set[str]
    ) -> str:
        """Pick the single most relevant verbatim sentence, capped at 25 words.

        The text is whitespace-normalized the same way the validator does it,
        so the excerpt is always a literal substring of the stored document.
        """
        flat = " ".join(policy_text.split())
        sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(flat) if s.strip()]
        if not sentences:
            return ""

        best_sentence, best_score = "", -1
        for sentence in sentences:
            tokens = _tokens(sentence)
            lowered = sentence.lower()
            score = len(complaint_tokens & tokens) + sum(
                2 for cue in category_tokens if cue in lowered
            )
            if score > best_score:
                best_sentence, best_score = sentence, score

        words = best_sentence.split(" ")
        if len(words) > 25:
            return " ".join(words[:25])
        return best_sentence

    # -- text generation --------------------------------------------------

    #: Per-category steps as (title_bg, detail_bg, title_en, detail_en). The
    #: stand-in cannot read an individual complaint, so these are the generic
    #: steps for a category. Producing a plan shaped around what this customer
    #: actually wrote is precisely what the real engine adds.
    STEPS_BY_CATEGORY: dict[str, list[tuple[str, str, str, str]]] = {
        "unauthorized_transaction": [
            (
                "Блокирайте картата и потвърдете кога е блокирана",
                "Ако картата още е активна, загубата расте. Проверете статуса ѝ "
                "преди всичко друго и запишете точния час на блокиране.",
                "Block the card and confirm when it was blocked",
                "If the card is still live the loss keeps growing. Check its "
                "status before anything else and record the exact time.",
            ),
            (
                "Извлечете оспорените трансакции и ги сверете",
                "Сверете сумите, датите и търговеца с извлечението. Проверете "
                "дали има и други трансакции, които клиентът не е забелязал.",
                "Pull the disputed transactions and reconcile them",
                "Check amounts, dates and merchant against the statement, and "
                "look for further transactions the customer has not spotted.",
            ),
            (
                "Проверете срока за chargeback",
                "Схемите на картовите оператори имат крайни срокове, които текат "
                "от датата на трансакцията, не от датата на жалбата.",
                "Check the chargeback deadline",
                "Card scheme deadlines run from the transaction date, not from "
                "the date the complaint arrived.",
            ),
        ],
        "payment_delay": [
            (
                "Проследете превода в платежната система",
                "Установете кога е подаден, кога е изпълнен и къде е спрял — при "
                "банката или при получаващата институция.",
                "Trace the transfer in the payment system",
                "Establish when it was submitted, when it executed, and where it "
                "stalled — here or at the receiving institution.",
            ),
            (
                "Определете дали забавата е по вина на банката",
                "От това зависи дали таксата подлежи на възстановяване и какво "
                "изобщо може да се каже на клиента.",
                "Determine whether the delay was the bank's fault",
                "This decides whether the fee is refundable and what can be said "
                "to the customer at all.",
            ),
        ],
        "fee_dispute": [
            (
                "Сверете таксата с тарифата към датата на начисляване",
                "Спорът почти винаги опира до това коя версия на тарифата е била "
                "в сила тогава, а не до текущата.",
                "Check the fee against the tariff in force on the charge date",
                "These disputes almost always turn on which version of the tariff "
                "applied then, not the current one.",
            ),
            (
                "Проверете условията за освобождаване от таксата",
                "Ако при откриването е обещано освобождаване, проверете какво е "
                "документирано, а не какво страните си спомнят.",
                "Check whether the customer qualified for an exemption",
                "If an exemption was promised at onboarding, check what was "
                "documented rather than what either side recalls.",
            ),
        ],
        "mis_selling": [
            (
                "Извлечете договора и всички приложения",
                "Проверете какво точно е подписано и дали спорната клауза е била "
                "в първоначалния договор, или е добавена с анекс.",
                "Retrieve the agreement and every annex",
                "Check what was actually signed, and whether the disputed term "
                "was in the original contract or added later.",
            ),
            (
                "Проверете какво е документирано при продажбата",
                "Запис на разговора или протокол от консултацията тежи повече от "
                "спомена на която и да е от страните.",
                "Check what was documented at the point of sale",
                "A call recording or advice record carries far more weight than "
                "either side's recollection.",
            ),
        ],
        "data_protection": [
            (
                "Препратете към ДЛЗД днес и не отговаряйте на клиента",
                "Срокът по ОРЗД е един месец и тече от получаването. Фронт-офис "
                "не обработва такива искания.",
                "Forward to the DPO today and do not reply to the customer",
                "The GDPR clock is one month from receipt, and front-office staff "
                "do not handle these requests.",
            ),
            (
                "Проверете какво подлежи на задължително съхранение",
                "Част от данните не могат да бъдат заличени поради ЗМИП и "
                "банковото законодателство; отказът се мотивира писмено.",
                "Check what must be retained regardless",
                "Some data cannot be erased under AML and banking law, and a "
                "refusal has to be given in writing with its legal basis.",
            ),
        ],
        "fraud_security": [
            (
                "Уведомете отдел Сигурност и ограничете сметката",
                "Ако достъпът още е компрометиран, всяко забавяне увеличава "
                "загубата. Това е първото действие, преди анализ на случая.",
                "Notify Security and restrict the account",
                "If access is still compromised every hour adds loss. Do this "
                "before analysing the case.",
            ),
            (
                "Вземете номера на полицейската преписка",
                "Ще е необходим за разследването и за евентуално застрахователно "
                "или chargeback производство.",
                "Get the police reference number",
                "It will be needed for the investigation and for any insurance or "
                "chargeback process.",
            ),
        ],
    }

    def _handling_plan(
        self,
        request: AnalysisRequest,
        category: str,
        flags: list[str],
        match: _PolicyMatch | None,
        confidence: float,
        language: str,
    ) -> list[dict]:
        bg = language == "bg"

        def step(title_bg: str, detail_bg: str, title_en: str, detail_en: str) -> dict:
            return {
                "title": title_bg if bg else title_en,
                "detail": detail_bg if bg else detail_en,
                "checklist": [],
            }

        # Lead with the limitation, so nobody mistakes a generic category
        # checklist for a plan written around what this customer actually said.
        plan = [
            step(
                "Прочетете оплакването сами — планът по-долу е типов",
                "Този план идва от офлайн заместващия механизъм, който "
                "класифицира по ключови думи и не чете случая. Стъпките са "
                "общите за категорията и не са съобразени с конкретното "
                "оплакване.",
                "Read the complaint yourself — the plan below is generic",
                "This plan came from the offline fallback, which classifies on "
                "keywords and does not read the case. The steps are the generic "
                "ones for the category, not tailored to what this customer wrote.",
            )
        ]

        for entry in self.STEPS_BY_CATEGORY.get(category, []):
            plan.append(step(*entry))

        if match is None:
            plan.append(
                step(
                    "Не заявявайте позиция по политиката на банката",
                    "В библиотеката няма приложимо правило за този случай. "
                    "Добавете клауза и стартирайте анализа отново, или "
                    "обработете случая ръчно.",
                    "Do not state a bank policy position",
                    "No clause in the library covers this. Add one and re-run the "
                    "analysis, or handle the case manually.",
                )
            )

        if confidence < self.confidence_floor:
            plan.append(
                step(
                    "Потвърдете категорията, преди да разчитате на срока",
                    f"Класификацията е с ниска увереност ({confidence:.0%}). "
                    "Срокът и органът за ескалация зависят от категорията, така "
                    "че грешка тук се пренася нататък.",
                    "Confirm the category before relying on the deadline",
                    f"Classification confidence is low ({confidence:.0%}). The "
                    "deadline and escalation body both follow from the category, "
                    "so an error here propagates.",
                )
            )

        if "legal_threat" in flags or "media_or_regulator_mention" in flags:
            plan.append(
                step(
                    "Уведомете Правен отдел преди какъвто и да е отговор",
                    "Клиентът споменава правни действия, регулатор или медии. "
                    "Отговор, изпратен без съгласуване, може да бъде цитиран "
                    "по-късно.",
                    "Notify Legal before anything goes out",
                    "The customer has mentioned legal action, a regulator or the "
                    "press. A reply sent without sign-off may be quoted back later.",
                )
            )

        return plan

    def _internal_summary(
        self,
        request: AnalysisRequest,
        category: str,
        severity: str,
        flags: list[str],
        match: _PolicyMatch | None,
        confidence: float,
        language: str,
    ) -> str:
        rulebook = get_rulebook()
        label = rulebook.category(category).label(language)
        amount = self._largest_amount(_normalize(request.complaint_text))
        basis = match.doc.title if match else NO_POLICY_MATCH
        flag_text = ", ".join(flags) if flags else ("няма" if language == "bg" else "none")
        if language == "bg":
            parts = [
                f"{label}; тежест {severity}; индикатори: {flag_text}.",
                f"Основание: {basis}.",
                f"Увереност на класификацията: {confidence:.0%}.",
            ]
            if amount:
                parts.insert(1, f"Посочена сума: около {amount:.2f}.")
        else:
            parts = [
                f"{label}; severity {severity}; flags: {flag_text}.",
                f"Basis: {basis}.",
                f"Classification confidence: {confidence:.0%}.",
            ]
            if amount:
                parts.insert(1, f"Amount referenced: about {amount:.2f}.")
        return " ".join(parts)

    def _handoff_note(
        self,
        category: str,
        flags: list[str],
        forced: bool,
        confidence: float,
        rulebook,
        language: str,
    ) -> str:
        rule = rulebook.deadline_rule_for(category)
        owner = rule.escalation(language)
        if forced:
            reason = rulebook.forced_human_reason(language)
        elif language == "bg":
            reason = (
                f"Класификацията е с ниска увереност ({confidence:.0%}), "
                "под прага за автоматичен проект на отговор."
            )
        else:
            reason = (
                f"Classification confidence is low ({confidence:.0%}), below the "
                "threshold for drafting a customer reply automatically."
            )

        if language == "bg":
            lines = [
                "Изисква се човешка намеса — не е генериран проект за клиента.",
                f"Причина: {reason}",
                f"Отговорник / ескалация: {owner}.",
                f"Срок за отговор: {rule.deadline_days} дни от получаване.",
            ]
            if "data_protection" in flags:
                lines.append(
                    "Задължително: препратете към ДЛЗД. Не отговаряйте на клиента "
                    "по този казус без съгласуване."
                )
            if "fraud_suspected" in flags:
                lines.append(
                    "Задължително: уведомете отдел Сигурност и проверете дали "
                    "картата/сметката са блокирани."
                )
        else:
            lines = [
                "Human review required — no customer draft was generated.",
                f"Reason: {reason}",
                f"Owner / escalation: {owner}.",
                f"Response deadline: {rule.deadline_days} days from receipt.",
            ]
            if "data_protection" in flags:
                lines.append(
                    "Mandatory: route to the DPO. Do not reply to the customer on "
                    "this matter without sign-off."
                )
            if "fraud_suspected" in flags:
                lines.append(
                    "Mandatory: notify Security and confirm whether the card or "
                    "account has been blocked."
                )
        return "\n".join(lines)

    def _customer_draft(
        self,
        request: AnalysisRequest,
        category: str,
        match: _PolicyMatch | None,
        language: str,
    ) -> str:
        rulebook = get_rulebook()
        rule = rulebook.deadline_rule_for(category)
        label = rulebook.category(category).label(language)
        reference = request.case_reference or "{{case_reference}}"
        greeting_name = request.complainant_name

        if language == "bg":
            greeting = (
                f"Уважаеми/а {greeting_name}," if greeting_name else "Уважаеми клиенти,"
            )
            body = [
                greeting,
                "",
                f"Благодарим Ви, че се обърнахте към нас. Регистрирахме Вашето "
                f"оплакване с номер {reference} и го класифицирахме като "
                f"„{label}“.",
                "",
                f"Ще разгледаме случая и ще Ви отговорим писмено най-късно до "
                f"{{{{deadline_date}}}} ({rule.deadline_days} дни от получаването). "
                "Ако ни е необходима допълнителна информация, ще се свържем с Вас.",
            ]
            if match:
                body += [
                    "",
                    f"Прилагаме вътрешното си правило „{match.doc.title}“: "
                    f"„{match.excerpt}“",
                ]
            body += [
                "",
                f"Ако отговорът ни не Ви удовлетвори, имате право да отнесете "
                f"случая до {rule.escalation('bg')}.",
                "",
                "С уважение,",
                "Отдел „Жалби и оплаквания“",
            ]
        else:
            greeting = f"Dear {greeting_name}," if greeting_name else "Dear customer,"
            body = [
                greeting,
                "",
                f"Thank you for contacting us. We have registered your complaint "
                f"under reference {reference} and classified it as "
                f"“{label}”.",
                "",
                f"We will review the case and reply to you in writing by "
                f"{{{{deadline_date}}}} at the latest ({rule.deadline_days} days "
                "from receipt). If we need further information, we will contact you.",
            ]
            if match:
                body += [
                    "",
                    f"The internal rule we are applying is “{match.doc.title}”: "
                    f"“{match.excerpt}”",
                ]
            body += [
                "",
                f"If our response does not resolve the matter, you may refer the "
                f"case to {rule.escalation('en')}.",
                "",
                "Kind regards,",
                "Complaints Team",
            ]
        return "\n".join(body)
