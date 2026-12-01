"""Rendering of the outbound messages Resolvia produces.

Two kinds only:

* acknowledgement — a fixed receipt sent when a complaint is registered. It is
  not a reply to the complaint and states no position, so it is not subject to
  the approval gate. It can be switched off entirely.
* case_reply — the approved draft. This is the message the approval gate
  protects; it is only ever built from text a reviewer signed off on.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from ...config import settings


@dataclass
class RenderedEmail:
    to_address: str
    subject: str
    body_text: str
    kind: str
    message_id: str
    from_address: str = ""
    reply_to: str = ""

    def as_mime(self) -> EmailMessage:
        message = EmailMessage()
        message["From"] = formataddr(
            (settings.email_from_name, self.from_address or settings.email_from)
        )
        message["To"] = self.to_address
        message["Subject"] = self.subject
        message["Message-ID"] = self.message_id
        message["Date"] = formatdate(localtime=True)
        message["Reply-To"] = self.reply_to or settings.email_reply_to
        message["X-Resolvia-Kind"] = self.kind
        message.set_content(self.body_text)
        return message


def _new_message_id() -> str:
    return make_msgid(domain="resolvia.invalid")


def render_acknowledgement(case) -> RenderedEmail:
    language = case.reply_language
    if language == "bg":
        subject = f"Получихме Вашата жалба — {case.reference}"
        body = "\n".join(
            [
                _greeting_bg(case.complainant_name),
                "",
                "Благодарим Ви. Регистрирахме Вашето оплакване със следния "
                f"референтен номер: {case.reference}.",
                "",
                "Ще го разгледаме и ще получите писмен отговор от служител на "
                "компанията. Моля, запазете референтния номер и го цитирайте при "
                "всяка следваща кореспонденция.",
                "",
                "Това съобщение е автоматично потвърждение за получаване и не "
                "представлява отговор по същество.",
                "",
                "С уважение,",
                "Отдел „Рекламации“",
            ]
        )
    else:
        subject = f"We have received your complaint — {case.reference}"
        body = "\n".join(
            [
                _greeting_en(case.complainant_name),
                "",
                "Thank you. Your complaint has been registered under reference "
                f"{case.reference}.",
                "",
                "We will review it and a member of staff will send you a written "
                "response. Please keep this reference and quote it in any further "
                "correspondence.",
                "",
                "This message is an automatic acknowledgement of receipt and is "
                "not a response on the substance of your complaint.",
                "",
                "Kind regards,",
                "Complaints Team",
            ]
        )
    return RenderedEmail(
        to_address=case.complainant_email,
        subject=subject,
        body_text=body,
        kind="acknowledgement",
        message_id=_new_message_id(),
    )


def render_case_reply(case, approved_body: str, approver_label: str) -> RenderedEmail:
    language = case.reply_language
    if language == "bg":
        subject = f"Отговор по Вашата жалба {case.reference}"
        footer = [
            "",
            "---",
            f"Референтен номер: {case.reference}",
            f"Отговорът е одобрен от: {approver_label}",
        ]
    else:
        subject = f"Response to your complaint {case.reference}"
        footer = [
            "",
            "---",
            f"Reference: {case.reference}",
            f"Approved by: {approver_label}",
        ]
    return RenderedEmail(
        to_address=case.complainant_email,
        subject=subject,
        body_text=approved_body.rstrip() + "\n" + "\n".join(footer),
        kind="case_reply",
        message_id=_new_message_id(),
    )


def _greeting_bg(name: str | None) -> str:
    return f"Уважаеми/а {name}," if name else "Уважаема госпожо / Уважаеми господине,"


def _greeting_en(name: str | None) -> str:
    return f"Dear {name}," if name else "Dear Sir or Madam,"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
