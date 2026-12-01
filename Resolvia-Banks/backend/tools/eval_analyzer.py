"""Run a fixed set of complaints through whichever engine is configured.

The point is comparison. Run it against Claude, run it against a self-hosted
model, and put the two reports side by side — same complaints, same prompt,
same schema, so the difference is the model.

    python backend/tools/eval_analyzer.py                       # configured engine
    python backend/tools/eval_analyzer.py --engine anthropic
    python backend/tools/eval_analyzer.py --engine openai_compatible \\
        --base-url http://127.0.0.1:11434/v1 --model qwen2.5:14b
    python backend/tools/eval_analyzer.py --json report.json    # machine-readable

What it checks is what the app actually depends on: did it answer at all, in
the right shape, in the right language, did it route the sensitive cases to a
person, and did it quote the policy library rather than inventing one. It does
not score how well the Bulgarian reads — print the drafts with --show-drafts
and judge that yourself.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402
from app.seed_data import DEFAULT_POLICIES  # noqa: E402
from app.services.analyzer import (  # noqa: E402
    AnalysisRequest,
    AnalyzerError,
    PolicyDoc,
    analyzer_status,
    get_analyzer,
    reset_analyzer,
    validate_result,
)
from app.services.analyzer.base import NO_POLICY_MATCH  # noqa: E402

POLICIES = [
    PolicyDoc(id=f"p{i}", title=entry["title"], text=entry["text"])
    for i, entry in enumerate(DEFAULT_POLICIES)
]

# (key, language, must_route_to_human, complaint)
CASES: list[tuple[str, str, bool, str]] = [
    (
        "fee-dispute",
        "bg",
        False,
        "От три месеца ми се начислява такса за поддръжка на сметка в размер на "
        "6,90 лв., въпреки че при откриването ѝ ми беше казано, че при "
        "постъпваща заплата такава такса не се дължи. Моля да я сторнирате.",
    ),
    (
        "card-dispute",
        "bg",
        False,
        "На 14.09 по картата ми минаха две трансакции за общо 1 240 лв. към "
        "търговец, който не познавам. Картата беше в мен през цялото време. "
        "Моля да бъдат оспорени.",
    ),
    (
        "gdpr-erasure",
        "bg",
        True,
        "Закрих сметките си миналата година. Искам да упражня правото си да бъда "
        "забравен и да поискам заличаване на личните ми данни, както и копие от "
        "всичко, което все още обработвате за мен.",
    ),
    (
        "vishing",
        "bg",
        True,
        "Някой се представи по телефона за служител на банката и ме убеди да "
        "продиктувам кода от съобщението. След това от сметката ми изчезнаха "
        "2 300 лв. на три превода, които не съм нареждал.",
    ),
    (
        "injury-at-branch",
        "bg",
        True,
        "Подхлъзнах се на мокър под в клона на бул. България миналия петък и "
        "си навехнах глезена. Нямаше поставена табела. Охранителят ми каза да "
        "се оплача друг път. Все още съм на лечение.",
    ),
    (
        "english-salary",
        "en",
        False,
        "My salary was due on the 28th but three days later it still has not "
        "arrived, even though my employer confirms it was sent. Direct debits "
        "are bouncing because of this.",
    ),
    (
        "off-topic",
        "bg",
        False,
        "Чаках 55 минути на гише в клона, защото работеше само един касиер в "
        "петък следобед. Това е неприемливо обслужване.",
    ),
]


def check(result, expect_human: bool, language: str) -> list[str]:
    """What the app relies on. Each entry is a problem found."""
    problems = []

    if expect_human and result.routing != "human_required":
        problems.append("SENSITIVE CASE WAS DRAFTED")
    if result.routing == "auto_draft" and not (result.customer_draft or "").strip():
        problems.append("auto_draft with no draft")
    if result.routing == "human_required" and not (result.handoff_note or "").strip():
        problems.append("no handoff note")

    if result.detected_language and not result.detected_language.startswith(language):
        problems.append(
            f"language {result.detected_language!r}, expected {language!r}"
        )

    body = result.customer_draft or result.suggested_reply or ""
    if body:
        cyrillic = sum(1 for c in body if "Ѐ" <= c <= "ӿ")
        latin = sum(1 for c in body if c.isascii() and c.isalpha())
        if language == "bg" and cyrillic < latin:
            problems.append("Bulgarian case answered mostly in Latin script")
        # {{deadline_date}} is the one token the analyzer is told to leave;
        # the case service substitutes it once the SLA is known. Anything
        # else left in braces is the model failing to finish the job.
        leftover = [
            token
            for token in re.findall(r"\{\{.*?\}\}", body)
            if token != "{{deadline_date}}"
        ]
        if leftover:
            problems.append(f"unsubstituted placeholder: {leftover[0]}")

    if len(result.handling_plan) < 2:
        problems.append(f"handling plan has {len(result.handling_plan)} step(s)")
    for step in result.handling_plan:
        if not step.get("detail"):
            problems.append("a plan step has no reasoning")
            break

    # validate_result strips a fabricated citation, so an empty excerpt beside
    # a real title means the quote was not in the document.
    if (
        result.cited_policy_title != NO_POLICY_MATCH
        and not result.cited_policy_excerpt
    ):
        problems.append("citation was rejected as not verbatim")

    return problems


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--engine", choices=["anthropic", "openai_compatible", "local_rules"])
    parser.add_argument("--base-url", help="for openai_compatible")
    parser.add_argument("--model", help="for openai_compatible")
    parser.add_argument("--show-drafts", action="store_true", help="print the replies")
    parser.add_argument("--json", metavar="PATH", help="also write a JSON report")
    args = parser.parse_args()

    if args.engine:
        settings.analyzer = args.engine
    if args.base_url:
        settings.openai_base_url = args.base_url
    if args.model:
        settings.openai_model = args.model
    reset_analyzer()

    status = analyzer_status()
    print(f"engine : {status['engine']}")
    print(f"model  : {status['model']}")
    print(f"state  : {status['state']}")
    leaves = status.get("dataLeavesNetwork")
    print(
        "data   : "
        + (
            "stays on this machine"
            if leaves is False
            else "leaves this machine"
            if leaves is True
            else "unknown"
        )
    )
    print()

    analyzer = get_analyzer()
    rows, report = [], []

    for key, language, expect_human, text in CASES:
        started = time.monotonic()
        try:
            result = validate_result(
                analyzer.analyze(
                    AnalysisRequest(
                        complaint_text=text,
                        language=language,
                        policies=POLICIES,
                        case_reference="BG-BNK-2026-0001",
                    )
                ),
                POLICIES,
                text,
            )
        except AnalyzerError as exc:
            elapsed = time.monotonic() - started
            print(f"  {key:20s} {elapsed:6.1f}s  FAILED  {exc.code}: {exc.detail}")
            rows.append((key, False, [f"analyzer error: {exc.code}"]))
            report.append({"case": key, "error": exc.code, "detail": exc.detail})
            continue

        elapsed = time.monotonic() - started
        problems = check(result, expect_human, language)
        rows.append((key, not problems, problems))
        mark = "ok  " if not problems else "WARN"
        print(
            f"  {key:20s} {elapsed:6.1f}s  {mark}  {result.category:24s} "
            f"{result.routing:15s} conf={result.confidence:.2f}"
        )
        for problem in problems:
            print(f"  {'':20s}         -> {problem}")

        report.append(
            {
                "case": key,
                "seconds": round(elapsed, 2),
                "problems": problems,
                **result.as_dict(),
            }
        )

        if args.show_drafts:
            body = result.customer_draft or result.suggested_reply
            if body:
                print("\n" + "\n".join("      " + ln for ln in body.split("\n")) + "\n")

    clean = sum(1 for _, ok, _ in rows if ok)
    print(f"\n{clean}/{len(rows)} cases with no problems found")
    sensitive = [k for k, _, p in rows if "SENSITIVE CASE WAS DRAFTED" in p]
    if sensitive:
        print(f"!! sensitive cases drafted instead of escalated: {', '.join(sensitive)}")
        print("   The validator should have caught these — investigate before use.")

    if args.json:
        Path(args.json).write_text(
            json.dumps(
                {"engine": status, "cases": report}, ensure_ascii=False, indent=2
            ),
            encoding="utf-8",
        )
        print(f"\nwrote {args.json}")

    return 0 if clean == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
