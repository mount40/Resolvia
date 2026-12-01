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
# closes it. Data-protection and fraud cases ignore this — the routing rule
# forces them to a human and no draft exists to act on.
SCENARIOS: list[dict] = [
    {
        "key": "card-dispute",
        "days_ago": 12,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Ивайло Димитров",
        "email": "ivaylo.dimitrov@example.invalid",
        "outcome": "review",
        "text": (
            "Здравейте, на 14.09 по картата ми са минали две трансакции за общо "
            "1 240 лв. към търговец, който не познавам. Не съм правил тези "
            "плащания и картата беше в мен през цялото време. Моля да бъдат "
            "оспорени и сумата да ми бъде възстановена. Картата вече я блокирах "
            "през мобилното приложение."
        ),
    },
    {
        "key": "payment-delay-critical",
        "days_ago": 13,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Радостина Колева",
        "email": "r.koleva@example.invalid",
        "outcome": "review",
        "text": (
            "Наредих превод от 3 200 лв. към друга банка в понеделник сутрин, но "
            "и до днес сумата не е постъпила при получателя. Таксата обаче е "
            "удържана веднага. Това ми създава сериозен проблем, защото с този "
            "превод трябваше да платя доставчик. Моля за спешна проверка."
        ),
    },
    {
        "key": "fee-overdue",
        "days_ago": 38,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Георги Петров",
        "email": "g.petrov@example.invalid",
        "outcome": "changes",
        "text": (
            "От три месеца ми се начислява такса за поддръжка на сметка в размер "
            "на 6,90 лв., въпреки че при откриването ѝ ми беше казано, че при "
            "постъпваща заплата тази такса не се дължи. Заплатата ми постъпва "
            "всеки месец по същата сметка. Моля да ми обясните на какво основание "
            "е начислена таксата и да я сторнирате."
        ),
    },
    {
        "key": "fee-sent",
        "days_ago": 4,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Милена Стоева",
        "email": "m.stoeva@example.invalid",
        "outcome": "send",
        "reply": (
            "Уважаеми/а {name},\n\n"
            "Разгледахме оплакването Ви с номер {reference} и потвърждаваме, че "
            "таксата за теглене е начислена в противоречие с действащата Тарифа "
            "за такси и комисиони.\n\n"
            "Сумата е сторнирана в пълен размер и ще бъде отразена по сметката Ви "
            "до два работни дни. Извиняваме се за причиненото неудобство.\n\n"
            "С уважение,\n"
            "Отдел „Жалби и оплаквания“"
        ),
        "text": (
            "Начислена ми е такса за теглене от банкомат, въпреки че според "
            "тарифата първите пет тегления месечно са безплатни. Това е четвъртото "
            "ми теглене за месеца. Моля таксата да бъде сторнирана."
        ),
    },
    {
        "key": "mis-selling-en",
        "days_ago": 6,
        "channel": Channel.agent_console,
        "language": EN,
        "name": "Daniel Novak",
        "email": "d.novak@example.invalid",
        # Routes to a human whatever we ask for here: the policy library is
        # Bulgarian and has no mis-selling clause, so nothing can ground a
        # draft and the grounding rule refuses to invent one. Kept in the demo
        # precisely because that is worth showing.
        "outcome": "review",
        "text": (
            "When I signed the loan agreement last year I was told the payment "
            "protection insurance was optional, but it was added to the contract "
            "and I have been paying for it every month since. The terms were not "
            "explained to me and I was misled about the total cost. I would like "
            "the insurance cancelled and the premiums refunded."
        ),
    },
    {
        "key": "payment-delay-sent",
        "days_ago": 9,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Николай Василев",
        "email": "n.vasilev@example.invalid",
        "outcome": "send",
        # Worded to lean on the delay, not on money already taken: "такса",
        # "начислен" and "удържан" are strong fee-dispute cues and will win the
        # classification if the complaint dwells on them.
        "text": (
            "Наредих междубанков превод на 02.09 за 850 лв., но сумата постъпи "
            "при получателя чак на 05.09. Преводът беше нареден в рамките на "
            "работния ден и по сметката имаше достатъчно средства. Заради "
            "забавянето договорът ми с доставчика беше прекратен. Моля за "
            "проверка защо преводът е изпълнен извън стандартния срок."
        ),
        "reply": (
            "Уважаеми/а {name},\n\n"
            "Разгледахме оплакването Ви с номер {reference}. Проверката "
            "потвърди, че преводът е изпълнен извън стандартния срок по вина на "
            "банката.\n\n"
            "Удържаната такса по превода Ви е възстановена в пълен размер, а "
            "случаят е отнесен към звеното, обработило нареждането. Извиняваме "
            "се за причиненото неудобство.\n\n"
            "С уважение,\n"
            "Отдел „Жалби и оплаквания“"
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
            "Закрих всичките си сметки при вас миналата година. Искам да упражня "
            "правото си да бъда забравен и да поискам заличаване на личните ми "
            "данни, както и копие от всички данни, които все още обработвате за "
            "мен. Оттеглям и съгласието си за маркетингови съобщения, защото "
            "продължавам да получавам такива."
        ),
    },
    {
        "key": "fraud-phishing",
        "days_ago": 1,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Стефан Тодоров",
        "email": "s.todorov@example.invalid",
        "outcome": "review",
        "text": (
            "Вчера получих SMS уж от банката с линк за потвърждение и за съжаление "
            "въведох данните си от картата. Днес виждам, че от сметката ми са "
            "източени 4 800 лв. на няколко трансакции. Това е измама и вече подадох "
            "сигнал в полицията. Ако не получа съдействие, ще потърся адвокат и ще "
            "сезирам КЗП."
        ),
    },
    {
        "key": "email-intake",
        "days_ago": 8,
        "channel": Channel.email,
        "language": BG,
        "name": "Пенка Иванова",
        "email": "p.ivanova@example.invalid",
        "outcome": "review",
        "text": (
            "Subject: Неизпълнено периодично плащане\n\n"
            "Имамнареден периодичен превод за сметка за ток, който не е изпълнен "
            "този месец, въпреки че по сметката имаше достатъчно средства. "
            "Получих такса за закъснение от доставчика. Моля да проверите защо "
            "преводът не е минал."
        ),
    },
    {
        "key": "fee-closed",
        "days_ago": 21,
        "channel": Channel.web_form,
        "language": BG,
        "name": "Красимир Ангелов",
        "email": "k.angelov@example.invalid",
        "outcome": "close",
        "text": (
            "Оспорвам комисионата за поддръжка на разплащателната сметка за "
            "последните два месеца. Смятам, че тарифата е променена без да бъда "
            "уведомен предварително, както изисква договорът."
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
        # Data-protection and fraud are forced to a human; there is no draft to
        # act on, so any outcome other than review is not applicable.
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
                    "Клиентът оттегли оплакването по телефона. Няма изпратен "
                    "отговор.",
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
