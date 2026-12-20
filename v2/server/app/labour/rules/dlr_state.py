"""The life of one project-day of labour entry, and what may be done to it.

    not entered -> awaiting confirmation -> approved (locked) -> R1 -> R2 (closed for good)
    or: no work (the whole project, with a reason)

Stored statuses are open, approved and no_work; "not entered" and "awaiting" are what an open day
looks like without and with entries. Each entry is confirmed by the boss of the engineer it belongs
to (decision A1.3); the day is approved when every entry is confirmed and nothing is missing.
"""
from __future__ import annotations

import datetime as dt
from typing import Iterable, Optional

from ...domain.model import RuleError

OPEN, APPROVED, NO_WORK = "open", "approved", "no_work"
NOT_ENTERED, AWAITING, REVISION_PENDING = "not_entered", "awaiting", "revision_pending"
STATUS_NAMES = {NOT_ENTERED: "Not entered", AWAITING: "Awaiting confirmation", APPROVED: "Approved",
                REVISION_PENDING: "Revision pending", NO_WORK: "No work"}
NO_WORK_REASONS = {"rain": "Rain", "holiday": "Holiday", "client_hold": "Client hold", "other": "Other"}
MAX_REVISIONS = 2


def shown_status(status: Optional[str], has_entries: bool, revision_pending: bool = False) -> str:
    if status == NO_WORK:
        return NO_WORK
    if status == APPROVED:
        return REVISION_PENDING if revision_pending else APPROVED
    return AWAITING if has_entries else NOT_ENTERED


def status_name(shown: str, revision_no: int = 0) -> str:
    name = STATUS_NAMES[shown]
    return "%s, R%d" % (name, revision_no) if shown == APPROVED and revision_no else name


def check_date(day: dt.date, today: dt.date, backdate_days: int, day_exists: bool) -> None:
    """A day can be entered today, or up to `backdate_days` back. A day already started stays open
    for its own entries until it is approved, however old it is."""
    if day > today:
        raise RuleError("Labour cannot be entered for a date that has not come yet")
    if not day_exists and (today - day).days > backdate_days:
        raise RuleError("This date is more than %d day%s back, so it can no longer be entered" % (backdate_days, "" if backdate_days == 1 else "s"))


def check_can_enter(day_status: Optional[str], entry_confirmed: bool) -> None:
    """Whether an entry may be saved or changed directly (not through a revision)."""
    if day_status == NO_WORK:
        raise RuleError("This date is marked as a no-work day. Remove that mark before entering labour.")
    if day_status == APPROVED:
        raise RuleError("This day is approved and locked. A change now needs a revision.")
    if entry_confirmed:
        raise RuleError("This entry has been confirmed. Ask the person who confirmed it, or wait for the day to be approved and raise a revision.")


def check_can_mark_no_work(day_status: Optional[str], has_entries: bool) -> None:
    if day_status == APPROVED:
        raise RuleError("This day is approved and locked")
    if has_entries:
        raise RuleError("Labour has already been entered for this date, so it cannot be marked as a no-work day")


def missing(assignments: Iterable[tuple], entered: Iterable[tuple]) -> list[tuple]:
    """Assignments (work order, engineer) that have no entry yet. The day cannot be approved while any remain."""
    have = set(entered)
    return [a for a in assignments if a not in have]


def check_can_revise(day_status: Optional[str], revision_no: int, revision_pending: bool, locked_by_payment: bool) -> None:
    if day_status != APPROVED:
        raise RuleError("Only an approved day is revised. This day is still open: change the entry itself.")
    if locked_by_payment:
        raise RuleError("This day is inside an approved weekly payment list. Correct it with an adjustment in next week's list.")
    if revision_pending:
        raise RuleError("A revision of this day is already waiting for approval")
    if revision_no >= MAX_REVISIONS:
        raise RuleError("This day has been revised twice and is closed for good")
