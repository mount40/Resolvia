"""Offline, deterministic analyzer.

This is the default engine. It makes no network calls of any kind, which is
what lets the whole demo run on an isolated machine, and it is deterministic,
which makes the routing gate testable. A real deployment swaps it for
AnthropicAnalyzer by setting RESOLVIA_ANALYZER=anthropic.

The classification is keyword scoring over Bulgarian and English cues. It is
intentionally conservative: whenever the signal is weak, or an adverse-event,
falsified-medicine, medical-advice or data-protection cue appears, the case is
pushed to a human instead of being drafted.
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
# Lexicons. Weight 3 for cues that are close to decisive, 1-2 for supporting.
# --------------------------------------------------------------------------

CATEGORY_CUES: dict[str, list[tuple[str, int]]] = {
    "adverse_reaction": [
        ("нежелана реакция", 3), ("нежелани реакции", 3), ("страничен ефект", 3),
        ("странични ефекти", 3), ("алергия", 3), ("алергичн", 3), ("обрив", 3),
        ("подуване", 2), ("задух", 3), ("гадене", 2), ("повръщ", 2),
        ("повърна", 2), ("глътна", 3), ("погълна", 3), ("по погрешка", 2),
        ("виене на свят", 2), ("световъртеж", 2), ("сърцебиене", 2),
        ("припад", 3), ("бърза помощ", 3), ("хоспитализ", 3), ("предозир", 3),
        ("не действа", 2), ("не подейства", 2), ("липса на ефект", 3),
        ("след прием", 2), ("след като пих", 2), ("след като взех", 2),
        ("side effect", 3), ("adverse", 3), ("allerg", 3), (" rash", 2),
        ("swelling", 2), ("vomit", 2), ("dizz", 2), ("hospital", 2),
        ("overdose", 3), ("did not work", 2), ("after taking", 2),
    ],
    "product_quality": [
        ("натрошен", 3), ("счупен", 2), ("ронлив", 3), ("потъмн", 2),
        ("петна", 3), ("утайка", 3), ("мътен", 3), ("чужд предмет", 3),
        ("чуждо тяло", 3), ("косъм", 3), ("гнездо", 2), ("липсва таблетка", 3),
        ("по-малко таблетки", 3), ("мирише", 2), ("миризма", 2), ("изтича", 2),
        ("кристализ", 3), ("дефект", 3), ("качеството", 2), ("партид", 1),
        ("crumbled", 3), ("broken tablet", 3), ("discolo", 3), ("particles", 3),
        ("foreign", 3), ("cloudy", 3), ("smell", 2), ("leak", 2),
        ("missing tablet", 3), ("defect", 3), ("batch", 1),
    ],
    "packaging_labelling": [
        ("листовка", 3), ("етикет", 3), ("не се чете", 3),
        ("не може да се прочете", 3), ("изтрит", 2), ("на годност", 2),
        ("надпис", 2), ("капачка", 2), ("дозатор", 2), ("мерителн", 2),
        ("опаковка", 1), ("кутия", 1), ("блистер", 1),
        ("leaflet", 3), ("label", 3), ("illegible", 3), ("packaging", 2),
        ("expiry date", 2), ("dosing cup", 2),
    ],
    "falsified_product": [
        ("фалшив", 3), ("фалшифицир", 3), ("менте", 3), ("имитация", 3),
        ("не е оригинал", 3), ("неоригинал", 3), ("защитна лепенка", 3),
        ("онлайн магазин", 2), ("по-ниска цена", 1),
        ("counterfeit", 3), ("falsified", 3), ("fake", 3), ("not genuine", 3),
        ("tamper", 3), ("online shop", 2),
    ],
    "availability_supply": [
        ("няма наличност", 3), ("не мога да намеря", 3), ("няма доставка", 3),
        ("изчерпан", 3), ("недостиг", 3), ("кога ще има", 3),
        ("спрян от продажба", 3), ("липсва в аптеките", 3), ("наличност", 2),
        ("наличен", 2), ("няма го", 2),
        ("out of stock", 3), ("shortage", 3), ("unavailable", 3),
        ("can't find", 3), ("cannot find", 3), ("discontinued", 3),
        ("availability", 2),
    ],
    "order_delivery": [
        ("фактур", 3), ("пратка", 3), ("приемател", 3), ("кредитно известие", 3),
        ("търговец на едро", 3), ("доставка", 2), ("поръча", 2),
        ("дистрибутор", 2), ("количество", 1), ("аптека", 1),
        ("invoice", 3), ("shipment", 3), ("credit note", 3), ("wholesaler", 3),
        ("delivery", 2), ("my order", 2), ("our order", 2),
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
}

#: Categories where a misroute is the expensive error. Any credible signal for
#: one of these wins the classification even without the highest score.
SENSITIVE_CATEGORIES = ("adverse_reaction", "falsified_product", "data_protection")

# Cues are substrings, so short ones are chosen with care: "press" would match
# "blood pressure", "съд" would match "съдържание", "иал" would match
# "специално". Hence the longer forms below.
SEVERITY_ESCALATORS: list[tuple[str, int]] = [
    ("спешно", 1), ("незабавно", 1), ("urgent", 1), ("immediately", 1),
    ("адвокат", 2), ("съдебн", 2), ("ще съдя", 2), ("lawyer", 2), ("court", 2),
    ("кзп", 2), ("агенция по лекарствата", 2), ("регулатор", 2),
    ("regulator", 2), ("медии", 2), ("телевизия", 2), ("journalist", 2),
    ("цялата партида", 2), ("всички опаковки", 2), ("whole batch", 2),
    ("дете", 1), ("бебе", 1), ("child", 1), ("baby", 1),
]

VULNERABILITY_CUES = [
    "възрастн", "пенсионер", "инвалид", "тежко болен", "онкоболен",
    "бременна", "кърм", "бебе", "детето ми", "сина ми", "дъщеря ми",
    "elderly", "pensioner", "disabled", "terminally ill", "pregnant",
    "breastfeed", "my baby", "my child",
]

MEDICAL_ADVICE_CUES = [
    "да продължа ли", "да продължи ли", "да спра ли", "да спре ли",
    "мога ли да пия", "може ли да пие", "може ли да приема", "мога ли да приемам",
    "какво да пия вместо", "с какво да го заменя", "каква доза",
    "should i stop", "should i continue", "can i take", "is it safe to take",
    "what should i take instead", "what dose",
]

COLD_CHAIN_CUES = [
    "температурен режим", "хладилн", "студена верига", "замръзн", "затоплен",
    "cold chain", "temperature excursion", "not refrigerated", "frozen",
]

LEGAL_THREAT_CUES = [
    "адвокат", "съдебн", "ще съдя", "в съда", "до съда", "правни действия",
    "lawyer", "court", "will sue", "legal action",
]

REGULATOR_CUES = [
    "кзп", "агенция по лекарствата", "изпълнителна агенция", "(иал)", " иал ",
    "министерство на здравеопазването", "рзи", "регионална здравна",
    "регулатор", "медии", "телевизия", "социалните мрежи", "фейсбук",
    "regulator", "drug agency", "ministry of health", "social media",
    "the media", "the press",
    "journalist", "ombudsman", "омбудсман",
]

REPEAT_CUES = [
    "пиша отново", "отново ви пиша", "отново се обръщам", "за втори път",
    "за трети път", "пак ви пиша", "already complained", "writing again",
    "second time", "third time",
]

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
        flags = self._flags(text, category)
        severity = self._severity(category, text, flags, rulebook)
        match = self._match_policy(request.policies, text, category)

        if match is None:
            confidence = min(confidence, 0.5)

        forced = bool(set(flags) & rulebook.forced_human_flags)
        # Not rulebook flags, but a generated reply to "should I keep taking
        # it?" is exactly what this engine must never produce, and a suspected
        # cold-chain failure needs QA's instructions, not a holding reply.
        medical = "medical_advice_sought" in flags
        cold_chain = "cold_chain_breach" in flags
        routing = (
            "human_required"
            if forced or medical or cold_chain or confidence < self.confidence_floor
            else "auto_draft"
        )

        summary = self._internal_summary(
            request, category, severity, flags, match, confidence, language
        )

        if routing == "human_required":
            handoff = self._handoff_note(
                category, flags, forced, medical, confidence, rulebook, language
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

        # Misrouting an adverse event, a falsified medicine or a data-protection
        # request is the expensive error, so any credible signal there wins
        # even without the highest score.
        for sensitive in SENSITIVE_CATEGORIES:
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

    def _flags(self, text: str, category: str) -> list[str]:
        flags: list[str] = []
        if category == "data_protection" or any(
            cue in text for cue, _ in CATEGORY_CUES["data_protection"] if len(cue) > 4
        ):
            flags.append("data_protection")
        if category == "adverse_reaction" or any(
            cue in text for cue, w in CATEGORY_CUES["adverse_reaction"] if w == 3
        ):
            flags.append("adverse_event")
        if category == "falsified_product" or any(
            cue in text for cue, w in CATEGORY_CUES["falsified_product"] if w == 3
        ):
            flags.append("falsified_suspected")
        if category in {"product_quality", "packaging_labelling"}:
            flags.append("quality_defect")
        if any(cue in text for cue in COLD_CHAIN_CUES):
            flags.append("cold_chain_breach")
        if any(cue in text for cue in MEDICAL_ADVICE_CUES):
            flags.append("medical_advice_sought")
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
        if "adverse_event" in flags or "falsified_suspected" in flags:
            bump += 2
        if "cold_chain_breach" in flags:
            bump += 1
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
        "adverse_reaction": [
            (
                "Предайте случая на Фармакологична бдителност днес",
                "Ден 0 тече от момента, в който сигналът е получен от служител, "
                "а не от момента, в който някой го прочете. Вътрешният срок е 24 "
                "часа, независимо дали случаят изглежда сериозен и дали връзката "
                "с продукта е ясна.",
                "Hand the case to Pharmacovigilance today",
                "Day 0 started when any employee received the report, not when "
                "someone read it. The internal deadline is 24 hours, whether or "
                "not the case looks serious and whether or not the product is "
                "clearly implicated.",
            ),
            (
                "Отбележете кои от четирите минимални елемента липсват",
                "Валиден доклад изисква идентифицируем пациент, идентифицируем "
                "подател, подозиран продукт и нежелана реакция. Посочете кое "
                "липсва, за да го поиска Фармакологична бдителност при първия "
                "контакт.",
                "Note which of the four minimum elements are missing",
                "A valid report needs an identifiable patient, an identifiable "
                "reporter, a suspect product and an adverse event. Say which are "
                "missing so Pharmacovigilance can ask for them in the first "
                "contact.",
            ),
            (
                "Не давайте медицински съвет",
                "Ако подателят пита дали да продължи лечението, единственият "
                "допустим отговор е да се консултира с лекуващия лекар или "
                "фармацевт, а при спешност — да позвъни на 112.",
                "Give no medical advice",
                "If the complainant asks whether to keep taking the medicine, the "
                "only acceptable answer is to consult their physician or "
                "pharmacist, or to call 112 in an emergency.",
            ),
        ],
        "product_quality": [
            (
                "Поискайте опаковката и оставащия продукт",
                "Без физическата мостра Осигуряване на качеството не може да "
                "изследва партидата, а пациентите често изхвърлят дефектна "
                "опаковка в рамките на дни.",
                "Ask for the pack and the remaining product",
                "Without the physical sample QA cannot test the batch, and "
                "patients often throw a faulty pack away within days.",
            ),
            (
                "Проверете за други рекламации по същата партида",
                "Повече от една рекламация за една партида може да означава "
                "системен дефект и да наложи оценка от Квалифицираното лице за "
                "изтегляне от пазара.",
                "Check for other complaints against the same batch",
                "More than one complaint against a batch can point to a "
                "systematic defect and may need the Qualified Person to assess a "
                "recall.",
            ),
            (
                "Сверете с референтните мостри и партидния запис",
                "Добрата производствена практика изисква референтни мостри да се "
                "пазят поне година след изтичане на годността — потвърдете с QA, "
                "че за тази партида са налични.",
                "Compare against reference samples and the batch record",
                "EU GMP requires reference samples to be kept for at least a year "
                "after expiry — confirm with QA that this batch's samples are "
                "available.",
            ),
        ],
        "packaging_labelling": [
            (
                "Установете дали опаковката е била отваряна",
                "Липсваща листовка в неотваряна опаковка е въпрос към "
                "производството; в отваряна опаковка може да е въпрос на "
                "дистрибуция или подправяне.",
                "Establish whether the pack had been opened",
                "A missing leaflet in an unopened pack is a manufacturing "
                "question; in an opened one it may be a distribution or tampering "
                "question.",
            ),
            (
                "Проверете партидата на опаковъчната линия",
                "Липсваща листовка или нечетлив срок на годност често засягат "
                "цяла серия от една опаковъчна линия, а не една кутия.",
                "Check the batch on the packaging line",
                "A missing leaflet or illegible expiry date often affects a whole "
                "run from one packaging line, not a single box.",
            ),
        ],
        "falsified_product": [
            (
                "Предайте на QA и Квалифицираното лице днес",
                "Фалшифициран продукт в обращение е риск за всеки пациент, който "
                "го купи. Компетентните органи трябва да бъдат уведомени без "
                "забавяне.",
                "Hand to QA and the Qualified Person today",
                "A falsified product in circulation endangers every patient who "
                "buys it, and the competent authorities must be told without "
                "delay.",
            ),
            (
                "Поискайте опаковката непокътната и източника на покупката",
                "Мястото и датата на покупка показват дали продуктът е минал през "
                "законната верига на доставки. Уникалният идентификатор може да "
                "бъде проверен в системата за верификация.",
                "Ask for the intact pack and where it was bought",
                "Where and when it was bought shows whether the pack came through "
                "the legal supply chain, and the unique identifier can be checked "
                "against the verification system.",
            ),
            (
                "Не потвърждавайте и не отричайте, че е фалшификат",
                "Заключението е на QA след проверка. Преждевременно твърдение в "
                "която и да е посока може да бъде цитирано по-късно.",
                "Neither confirm nor deny that it is falsified",
                "That conclusion belongs to QA after verification. A premature "
                "statement either way may be quoted back later.",
            ),
        ],
        "availability_supply": [
            (
                "Проверете статуса на доставките при търговците на едро",
                "Разберете дали има прекъсване в производството, или продуктът е "
                "наличен, но не достига до тази аптека или регион.",
                "Check supply status with the wholesalers",
                "Find out whether production is interrupted, or whether stock "
                "exists but is not reaching this pharmacy or region.",
            ),
            (
                "Не препоръчвайте заместващ продукт",
                "Смяната на терапията е решение на лекуващия лекар. Ако пациентът "
                "зависи от продукта и няма алтернатива, ескалирайте случая.",
                "Do not suggest a substitute",
                "Changing therapy is the physician's decision. If the patient "
                "depends on the product and has no alternative, escalate.",
            ),
        ],
        "order_delivery": [
            (
                "Сверете фактурата с приемателния протокол",
                "Разлика в количеството се коригира с кредитно известие само след "
                "проверка на документите по доставката.",
                "Reconcile the invoice with the receiving record",
                "A quantity discrepancy is corrected by credit note only after "
                "the delivery documents have been checked.",
            ),
            (
                "Проверете кога е приета пратката",
                "Несъответствия се съобщават до 2 работни дни от получаването. "
                "Ако температурният режим е под съмнение, продуктите не се "
                "отпускат до получаване на указания.",
                "Check when the shipment was received",
                "Discrepancies must be reported within 2 business days of "
                "receipt. If the cold chain is in doubt, the product is not "
                "dispensed until instructions are given.",
            ),
        ],
        "data_protection": [
            (
                "Препратете към ДЛЗД днес и не отговаряйте на подателя",
                "Срокът по ОРЗД е един месец и тече от получаването. Служителите "
                "по рекламации не обработват такива искания.",
                "Forward to the DPO today and do not reply to the complainant",
                "The GDPR clock is one month from receipt, and complaints staff "
                "do not handle these requests.",
            ),
            (
                "Проверете дали има данни във фармакологичната бдителност",
                "Данни в доклади за нежелани реакции се пазят за срока по "
                "законодателството и не могат да бъдат заличени; отказът се "
                "мотивира писмено.",
                "Check for pharmacovigilance records",
                "Data held in adverse-event reports must be kept for the period "
                "the law requires and cannot be erased, and a refusal has to be "
                "given in writing with its legal basis.",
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
                    "Не заявявайте позиция по политиката на компанията",
                    "В библиотеката няма приложимо правило за този случай. "
                    "Добавете клауза и стартирайте анализа отново, или "
                    "обработете случая ръчно.",
                    "Do not state a company policy position",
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
                    "Подателят споменава правни действия, регулатор или медии. "
                    "Отговор, изпратен без съгласуване, може да бъде цитиран "
                    "по-късно.",
                    "Notify Legal before anything goes out",
                    "The complainant has mentioned legal action, a regulator or the "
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
        medical: bool,
        confidence: float,
        rulebook,
        language: str,
    ) -> str:
        rule = rulebook.deadline_rule_for(category)
        owner = rule.escalation(language)
        if forced:
            reason = rulebook.forced_human_reason(language)
        elif medical and language == "bg":
            reason = (
                "Подателят иска медицински съвет, какъвто може да даде само "
                "отдел „Медицинска информация“."
            )
        elif medical:
            reason = (
                "The complainant is asking for medical advice, which only "
                "Medical Information may give."
            )
        elif "cold_chain_breach" in flags and language == "bg":
            reason = (
                "Съмнение за нарушен температурен режим. Само Осигуряване на "
                "качеството може да реши дали продуктът е годен."
            )
        elif "cold_chain_breach" in flags:
            reason = (
                "A cold-chain failure is suspected. Only Quality Assurance can "
                "decide whether the product is still usable."
            )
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
                "Изисква се човешка намеса — не е генериран проект за подателя.",
                f"Причина: {reason}",
                f"Отговорник / ескалация: {owner}.",
                f"Срок за отговор: {rule.deadline_days} дни от получаване.",
            ]
            if "data_protection" in flags:
                lines.append(
                    "Задължително: препратете към ДЛЗД. Не отговаряйте на подателя "
                    "по този казус без съгласуване."
                )
            if "adverse_event" in flags:
                lines.append(
                    "Задължително: предайте на Фармакологична бдителност до 24 часа "
                    "от получаването. Не давайте медицински съвет."
                )
            if "falsified_suspected" in flags:
                lines.append(
                    "Задължително: уведомете Осигуряване на качеството и "
                    "Квалифицираното лице днес. Подателят не бива да използва продукта."
                )
            if "medical_advice_sought" in flags:
                lines.append(
                    "Задължително: насочете медицинския въпрос към отдел "
                    "„Медицинска информация“."
                )
        else:
            lines = [
                "Human review required — no draft reply was generated.",
                f"Reason: {reason}",
                f"Owner / escalation: {owner}.",
                f"Response deadline: {rule.deadline_days} days from receipt.",
            ]
            if "data_protection" in flags:
                lines.append(
                    "Mandatory: route to the DPO. Do not reply to the complainant on "
                    "this matter without sign-off."
                )
            if "adverse_event" in flags:
                lines.append(
                    "Mandatory: hand to Pharmacovigilance within 24 hours of receipt. "
                    "Give no medical advice."
                )
            if "falsified_suspected" in flags:
                lines.append(
                    "Mandatory: notify Quality Assurance and the Qualified Person "
                    "today. The complainant should not use the product."
                )
            if "medical_advice_sought" in flags:
                lines.append(
                    "Mandatory: pass the medical question to Medical Information."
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
                f"Уважаеми/а {greeting_name},"
                if greeting_name
                else "Уважаема госпожо / Уважаеми господине,"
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
            if rule.family == "quality":
                body += [
                    "",
                    "Моля, запазете опаковката и оставащия продукт и ни посочете "
                    "партидния номер и срока на годност, отпечатани на опаковката, "
                    "ако все още не сте го направили.",
                ]
            body += [
                "",
                f"Ако отговорът ни не Ви удовлетвори, имате право да отнесете "
                f"случая до {rule.escalation('bg')}.",
                "",
                "С уважение,",
                "Отдел „Рекламации“",
            ]
        else:
            greeting = f"Dear {greeting_name}," if greeting_name else "Dear Sir or Madam,"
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
            if rule.family == "quality":
                body += [
                    "",
                    "Please keep the pack and any remaining product, and send us "
                    "the batch number and expiry date printed on the pack if you "
                    "have not already done so.",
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
