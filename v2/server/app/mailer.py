"""Emails a purchase order to the vendor, with the PDF attached, from the company's own mailbox.

Set on the server (never in the repository):
  MIS_SMTP_USER      the mailbox that sends
  MIS_SMTP_PASSWORD  an app password for that mailbox, not its sign-in password
  MIS_SMTP_HOST      optional, defaults to smtp.gmail.com (Google Workspace)
Without the first two, sending is off and the screen opens the sender's own mail app instead."""
from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

from . import db, pdfdocs, pos
from .accounts import email_ok
from .core import Ctx, log, need, text
from .domain import model
from .domain.model import RuleError


def settings():
    user = os.environ.get("MIS_SMTP_USER", "").strip()
    password = os.environ.get("MIS_SMTP_PASSWORD", "").replace(" ", "")   # Google shows app passwords in groups of four
    if not user or not password:
        return None
    return os.environ.get("MIS_SMTP_HOST", "").strip() or "smtp.gmail.com", user, password


def email_po(ctx: Ctx, po_id: str, data: dict) -> None:
    need(ctx, model.PO_CREATE, "send purchase orders")
    po = pos.load(ctx, po_id)
    if po["status"] not in ("issued", "partially_fulfilled"):
        raise RuleError("Only an issued purchase order is sent to the vendor")
    found = settings()
    if not found:
        raise RuleError("Email is not set up on the server yet")
    host, user, password = found
    to = email_ok(data.get("to") or "")
    body = text(data.get("message"), "The message", 5000)
    company = db.row(ctx.conn, "SELECT name FROM companies WHERE id=?", (ctx.company_id,))["name"]
    pdf, filename = pdfdocs.po_pdf(ctx, po_id)

    m = EmailMessage()
    m["From"] = formataddr((company, user))
    m["To"] = to
    m["Subject"] = "Purchase Order %s from %s" % (po["number"], company)
    m.set_content(body)
    m.add_attachment(pdf, maintype="application", subtype="pdf", filename=filename)
    try:
        with smtplib.SMTP_SSL(host, 465, timeout=20, context=ssl.create_default_context()) as server:
            server.login(user, password)
            server.send_message(m)
    except smtplib.SMTPAuthenticationError:
        raise RuleError("The mailbox did not accept the app password. Ask the administrator to check it.")
    except (smtplib.SMTPException, OSError):
        raise RuleError("The email could not be sent. Try again in a minute.")
    log(ctx.conn, "po", po_id, ctx.id, "Emailed to the vendor with the PDF", "To " + to)
