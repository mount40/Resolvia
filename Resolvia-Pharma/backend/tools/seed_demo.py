"""Populate the database with a realistic spread of cases for a demo.

    python backend/tools/seed_demo.py           # add the demo cases
    python backend/tools/seed_demo.py --reset   # clear cases first, then add

Every case is created through the normal service functions, so the audit
trail, the SLA computation and the outbox all come out exactly as they would
in use — nothing is written straight into the tables.

Receipt dates are backdated so the queue shows a real spread of deadline
urgency, including one breached case. Complainants use RFC 2606 reserved
domains, which can never resolve.

Stop the backend before running this: SQLite does not enjoy two writers.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import delete, select  # noqa: E402

from app import seed  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import SessionLocal, create_all  # noqa: E402
from app.models import (  # noqa: E402
    AuditEvent,
    Case,
    CaseSequence,
    Channel,
    InboundEmail,
    OutboundEmail,
    User,
)
from app.services import cases as case_service  # noqa: E402

BG = "bg"
EN = "en"

# (key, days_ago, channel, language, name, email, text, outcome)
#
# outcome is what a handler then did: "review" leaves it awaiting review,
# "send" approves and sends, "changes" sends it back for rework, "close"
# closes it. Adverse-event, falsified-medicine and data-protection cases ignore
# this — the routing rule forces them to a human and no draft exists to act on.
SCENARIOS: list[dict] = [
    {
        "key": "quality-crumbled",
        "days_ago": 12,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Ивайло Димитров",
        "email": "ivaylo.dimitrov@example.invalid",
        "outcome": "review",
        "text": (
            "Здравейте, вчера купих от аптека кутия таблетки 500 mg, 20 броя. "
            "При отварянето установих, че в два от блистерите таблетките са "
            "натрошени на прах, а едното гнездо е празно, въпреки че фолиото не "
            "е разкъсано. Партиден номер 2408153, годен до 08.2027. Не съм "
            "приемал от тези таблетки. Пазя кутията и касовата бележка."
        ),
    },
    {
        "key": "shortage-critical",
        "days_ago": 29,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Радостина Колева",
        "email": "r.koleva@example.invalid",
        "outcome": "review",
        "text": (
            "От месец не мога да намеря вашия продукт 120 mg в нито една аптека "
            "в Пловдив. Навсякъде ми казват, че няма доставка и не знаят кога "
            "ще има. Кога се очаква да бъде наличен?"
        ),
    },
    {
        "key": "leaflet-overdue",
        "days_ago": 34,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Георги Петров",
        "email": "g.petrov@example.invalid",
        "outcome": "changes",
        "text": (
            "В кутията на сиропа за кашлица, който купих, нямаше листовка, а "
            "срокът на годност на дъното на кутията е почти изтрит и не може да "
            "се прочете. Продуктът не е отварян. Искам да знам дали е годен."
        ),
    },
    {
        "key": "dosing-spoon-sent",
        "days_ago": 4,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Милена Стоева",
        "email": "m.stoeva@example.invalid",
        "outcome": "send",
        # A reply written after the investigation concluded, so it may state
        # an outcome. A generated draft never may.
        "reply": (
            "Уважаеми/а {name},\n\n"
            "Разгледахме Вашата рекламация с номер {reference}. Проверката на "
            "партидата потвърди, че в част от опаковките е липсвала мерителната "
            "лъжичка поради неизправност на опаковъчната линия, която вече е "
            "отстранена.\n\n"
            "Ще Ви изпратим нова опаковка на посочения от Вас адрес до пет "
            "работни дни. Благодарим Ви, че ни уведомихте, и се извиняваме за "
            "неудобството.\n\n"
            "С уважение,\n"
            "Отдел „Рекламации“"
        ),
        "text": (
            "В опаковката на сиропа нямаше мерителна лъжичка, а в листовката "
            "дозата е посочена в милилитри. Опаковката не е отваряна преди "
            "това. Партида 2407088, годен до 03.2027."
        ),
    },
    {
        "key": "invoice-en",
        "days_ago": 6,
        "channel": Channel.agent_console,
        "language": EN,
        "name": "Daniel Novak",
        "email": "d.novak@example.invalid",
        # A business customer writing in English: the reply is drafted in
        # English while the policy it cites stays in Bulgarian.
        "outcome": "review",
        "text": (
            "We are a pharmacy in Varna. Our delivery on 21 October was invoiced "
            "for 60 packs but only 50 arrived. The receiving record is signed by "
            "the courier and we have photos of the shipment. Please issue a "
            "credit note or deliver the missing quantity."
        ),
    },
    {
        "key": "delivery-sent",
        "days_ago": 9,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Николай Василев",
        "email": "n.vasilev@example.invalid",
        "outcome": "send",
        "text": (
            "Пиша от аптека „Здраве“ в Русе. В доставката от 21.10 по фактура "
            "№ 0045127 получихме 10 опаковки по-малко от поръчаните 60, а "
            "фактурата е за пълното количество. Приложени са приемателният "
            "протокол и снимка на пратката. Моля за корекция на фактурата."
        ),
        "reply": (
            "Уважаеми/а {name},\n\n"
            "Разгледахме рекламацията Ви с номер {reference}. Проверката на "
            "документите по доставката потвърди, че пратката е експедирана с 10 "
            "опаковки по-малко от фактурираното количество.\n\n"
            "Издадохме кредитно известие за разликата, което ще получите "
            "заедно със следващата доставка. Извиняваме се за неудобството.\n\n"
            "С уважение,\n"
            "Отдел „Рекламации“"
        ),
    },
    {
        "key": "gdpr-erasure",
        "days_ago": 3,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Антония Маринова",
        "email": "a.marinova@example.invalid",
        "outcome": "review",
        "text": (
            "Преди година подадох при вас сигнал за проблем с лекарство и "
            "оставих телефон и имейл. Искам да упражня правото си да бъда "
            "забравен и да поискам заличаване на личните ми данни, както и "
            "копие от всички данни, които обработвате за мен."
        ),
    },
    {
        "key": "adverse-reaction",
        "days_ago": 0,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Стефан Тодоров",
        "email": "s.todorov@example.invalid",
        "outcome": "review",
        "text": (
            "Майка ми е на 74 години. Преди пет дни лекарят ѝ смени лекарството "
            "за кръвно налягане с ваш продукт и от третия ден има силен обрив "
            "по ръцете и подуване около очите. Снощи се наложи да викаме бърза "
            "помощ. Да продължи ли да го пие? Ако някой не поеме отговорност, "
            "ще сезирам Изпълнителната агенция по лекарствата."
        ),
    },
    {
        "key": "falsified-online",
        "days_ago": 2,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Елена Христова",
        "email": "e.hristova@example.invalid",
        "outcome": "review",
        "text": (
            "Купих ваш продукт от онлайн магазин с много по-ниска цена. Кутията "
            "изглежда различно от тази, която взимам от аптеката — шрифтът е "
            "друг, няма защитна лепенка, а таблетките са с различен цвят. "
            "Мисля, че е менте. Не съм приемал от тях."
        ),
    },
    {
        "key": "email-cold-chain",
        "days_ago": 8,
        "channel": Channel.email,
        "language": BG,
        "name": "Пенка Иванова",
        "email": "p.ivanova@example.invalid",
        "outcome": "review",
        "text": (
            "Subject: Пратка с нарушен температурен режим\n\n"
            "Днешната доставка за аптеката пристигна в хладилна чанта, но "
            "охлаждащите елементи бяха напълно размразени, а индикаторът за "
            "температура е променил цвета си. Отделихме продуктите и не ги "
            "отпускаме. Моля за указания."
        ),
    },
    {
        "key": "availability-closed",
        "days_ago": 21,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Красимир Ангелов",
        "email": "k.angelov@example.invalid",
        "outcome": "close",
        "text": (
            "Аптеката в квартала ми казва, че вашият продукт е изчерпан при "
            "търговеца на едро. Кога ще има наличност отново?"
        ),
    },
]

def reset(db) -> None:
    """Clear cases and the logs. Users and the policy library are kept."""
    for table in (AuditEvent, OutboundEmail, InboundEmail, Case, CaseSequence):
        db.execute(delete(table))
    db.commit()
    for directory in (settings.outbox_dir, settings.maildrop_dir):
        for path in directory.glob("*.eml"):
            path.unlink()
    print("cleared existing cases, logs and outbox")


def build(db) -> list[Case]:
    compliance = db.execute(
        select(User).where(User.email == "compliance@resolvia.invalid")
    ).scalar_one_or_none()
    agent = db.execute(
        select(User).where(User.email == "agent@resolvia.invalid")
    ).scalar_one_or_none()
    if compliance is None or agent is None:
        raise SystemExit(
            "The demo users are missing. Start the backend once with "
            "RESOLVIA_SEED_DEMO_USERS=true, or remove backend/var/resolvia.db."
        )

    now = datetime.now(timezone.utc)
    created: list[Case] = []

    for scenario in SCENARIOS:
        case = case_service.create_case(
            db,
            complaint_text=scenario["text"],
            complainant_email=scenario["email"],
            complainant_name=scenario["name"],
            reply_language=scenario["language"],
            channel=scenario["channel"],
            actor=agent if scenario["channel"] is Channel.agent_console else None,
            actor_label=None
            if scenario["channel"] is Channel.agent_console
            else f"demo-seed <{scenario['email']}>",
        )

        # Backdate before analysis so the SLA is computed from the real receipt
        # date and the queue shows a spread of urgency.
        received = now - timedelta(days=scenario["days_ago"], hours=3)
        case.received_at = received
        db.flush()

        case_service.analyze_case(db, case, actor_label="system", reason="demo_seed")

        outcome = scenario["outcome"]
        # Adverse events, falsified medicines and data protection are forced to
        # a human; there is no draft to act on, so any outcome other than review
        # is not applicable.
        if case.routing is not None and case.routing.value == "auto_draft":
            if outcome == "send":
                case_service.approve_and_send(
                    db,
                    case,
                    body=scenario["reply"].format(
                        name=scenario["name"], reference=case.reference
                    ),
                    actor=compliance,
                    channel="admin_ui",
                )
            elif outcome == "changes":
                case_service.request_changes(
                    db,
                    case,
                    "Формулировката обещава конкретен изход. Моля преработете я "
                    "така, че да не поема ангажимент преди проверката.",
                    compliance,
                )
            elif outcome == "close":
                case_service.close_case(
                    db,
                    case,
                    "Подателят получи информация за наличността по телефона. Няма "
                    "изпратен писмен отговор.",
                    compliance,
                )

        db.commit()
        created.append(case)
        print(
            f"  {case.reference}  {case.status.value:<19} "
            f"{(case.category or '-'):<26} {scenario['key']}"
        )

    return created


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reset",
        action="store_true",
        help="delete existing cases, logs and outbox files first",
    )
    args = parser.parse_args()

    create_all()
    with SessionLocal() as db:
        seed.run(db)
        if args.reset:
            reset(db)
        print(f"seeding {len(SCENARIOS)} demo cases...")
        created = build(db)

        counts: dict[str, int] = {}
        for case in created:
            counts[case.status.value] = counts.get(case.status.value, 0) + 1

    print("\nby status:")
    for status, total in sorted(counts.items()):
        print(f"  {total}  {status}")
    print(f"\noutbox: {settings.outbox_dir}")
    print(
        "outbound backend: "
        f"{settings.email_outbound_backend}"
        + (
            "  (nothing left this machine)"
            if settings.email_outbound_backend != "smtp"
            else "  (REAL DELIVERY — these went out over SMTP)"
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
