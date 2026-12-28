"""WhatsApp messages through Meta's Cloud API. Off until these are set on the server:

  WHATSAPP_TOKEN            the access token of the WhatsApp Business app
  WHATSAPP_PHONE_NUMBER_ID  the sending number's id
  WHATSAPP_TEMPLATE         an approved template with one body variable (the reminder text)
"""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.request

log = logging.getLogger(__name__)


def number(phone) -> str | None:
    """The phone as WhatsApp wants it: digits with the country code. A ten-digit number is taken as Indian."""
    d = re.sub(r"\D", "", phone or "")
    if len(d) == 11 and d.startswith("0"):
        d = d[1:]
    if len(d) == 10:
        d = "91" + d
    return d if 11 <= len(d) <= 15 else None


def send(phone, text: str) -> int:
    """Sends one reminder. Returns 1 if Meta accepted it, else 0; a failure never breaks the job."""
    token, sender, template = (os.environ.get(k) for k in ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_TEMPLATE"))
    to = number(phone)
    if not (token and sender and template and to):
        return 0
    body = {"messaging_product": "whatsapp", "to": to, "type": "template",
            "template": {"name": template, "language": {"code": os.environ.get("WHATSAPP_LANGUAGE", "en")},
                         "components": [{"type": "body", "parameters": [{"type": "text", "text": text[:600]}]}]}}
    req = urllib.request.Request("https://graph.facebook.com/v21.0/%s/messages" % sender, data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10):
            return 1
    except OSError as e:
        log.warning("WhatsApp message not sent: %s", e)
        return 0
