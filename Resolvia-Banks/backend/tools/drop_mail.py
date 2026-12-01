"""Write a message into the local maildrop from the command line.

Useful for exercising the inbound channel without the admin UI.

    python backend/tools/drop_mail.py complaint \\
        --from customer@example.invalid \\
        --subject "Оспорвам такса" \\
        --body-file complaint.txt

    python backend/tools/drop_mail.py approve BG-BNK-2026-0001 \\
        --from compliance@resolvia.invalid \\
        --token "$RESOLVIA_APPROVAL_EMAIL_SECRET"

Then ingest it, either from the mail console or with:

    python backend/tools/drop_mail.py poll
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402
from app.seed_data import SAMPLE_COMPLAINTS  # noqa: E402

REPLY_MARKER = "--- REPLY BELOW ---"


def write(sender: str, name: str | None, subject: str, body: str) -> Path:
    message = EmailMessage()
    message["From"] = formataddr((name or "", sender))
    message["To"] = settings.email_from
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain="maildrop.invalid")
    message["Date"] = formatdate(localtime=True)
    message.set_content(body)

    settings.maildrop_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    path = settings.maildrop_dir / f"{stamp}-cli.eml"
    path.write_bytes(bytes(message))
    return path


def cmd_complaint(args: argparse.Namespace) -> int:
    if args.body_file:
        body = Path(args.body_file).read_text(encoding="utf-8")
    elif args.body:
        body = args.body
    elif args.sample:
        match = next((s for s in SAMPLE_COMPLAINTS if s["id"] == args.sample), None)
        if match is None:
            print(f"No sample {args.sample!r}. Available:", file=sys.stderr)
            for sample in SAMPLE_COMPLAINTS:
                print(f"  {sample['id']}  — {sample['label']}", file=sys.stderr)
            return 2
        body = match["text"]
    else:
        body = SAMPLE_COMPLAINTS[2]["text"]

    path = write(args.sender, args.name, args.subject, body)
    print(f"Wrote {path}")
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    command = "REJECT" if args.reject else "APPROVE"
    lines = [f"Approval-Token: {args.token}", ""]
    if args.reply_file:
        lines += [REPLY_MARKER, Path(args.reply_file).read_text(encoding="utf-8")]
    elif args.reply:
        lines += [REPLY_MARKER, args.reply]

    path = write(args.sender, args.name, f"{command} {args.reference.upper()}", "\n".join(lines))
    print(f"Wrote {path}")
    if not settings.allow_email_approvals:
        print(
            "Note: RESOLVIA_ALLOW_EMAIL_APPROVALS is false, so this message will be "
            "logged and rejected rather than acted on.",
            file=sys.stderr,
        )
    return 0


def cmd_poll(_: argparse.Namespace) -> int:
    from app.db import create_all, session_scope
    from app.services.mail import inbound

    create_all()
    with session_scope() as db:
        outcome = inbound.poll_once(db)
    print(outcome.as_dict())
    for note in outcome.notes:
        print(f"  ! {note}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    complaint = sub.add_parser("complaint", help="drop a customer complaint")
    complaint.add_argument("--from", dest="sender", default="customer@example.invalid")
    complaint.add_argument("--name", default="Test Customer")
    complaint.add_argument("--subject", default="Оплакване")
    complaint.add_argument("--body")
    complaint.add_argument("--body-file")
    complaint.add_argument("--sample", help="id of a canned sample complaint")
    complaint.set_defaults(func=cmd_complaint)

    approve = sub.add_parser("approve", help="drop an approval or rejection")
    approve.add_argument("reference")
    approve.add_argument("--from", dest="sender", default="compliance@resolvia.invalid")
    approve.add_argument("--name", default="Compliance Reviewer")
    approve.add_argument("--token", default=settings.approval_email_secret)
    approve.add_argument("--reply", help="replacement reply body")
    approve.add_argument("--reply-file")
    approve.add_argument("--reject", action="store_true")
    approve.set_defaults(func=cmd_approve)

    poll = sub.add_parser("poll", help="ingest everything in the maildrop")
    poll.set_defaults(func=cmd_poll)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
