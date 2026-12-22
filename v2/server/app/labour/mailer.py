"""Email from the labour module. Switched off (decision D5): the application has no mail service yet.

Every notice the module sends goes through `tell`, which writes the in-app notification and hands the
same text to `send`. When a mail service is chosen, `send` is the one place to connect it; nothing
else in the module needs to change.
"""
from __future__ import annotations

from typing import Iterable, Optional

from .. import core

ENABLED = False


def send(conn, member_ids: Iterable[str], subject: str, body: str) -> int:
    """Would email these people. Returns how many were sent: always 0 while switched off."""
    return 0


def tell(conn, member_ids: Iterable[Optional[str]], text: str, link: str, skip: Optional[str] = None) -> None:
    ids = [m for m in member_ids if m and m != skip]
    core.notify(conn, ids, text, link)
    if ENABLED:
        send(conn, ids, text, text)
