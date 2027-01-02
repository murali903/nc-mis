"""The life of a work order: its statuses and what may be done in each.

    draft -> pending approval -> active -> closed
       \\______________________/   (returned: back to draft)
    draft / pending approval / active -> cancelled   (only while nothing is recorded against it)

"Expired" is not a stored status: it is an active work order whose validity has run out. Daily
entry continues on it; payments and bills (later phases) do not until a revision extends it.
"""
from __future__ import annotations

import calendar
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, Optional

from ...domain.model import RuleError

DRAFT, PENDING, ACTIVE, CLOSED, CANCELLED = "draft", "pending_approval", "active", "closed", "cancelled"
EXPIRED = "expired"                       # shown, never stored
STATUS_NAMES = {DRAFT: "Draft", PENDING: "Pending approval", ACTIVE: "Active", EXPIRED: "Expired",
                CLOSED: "Closed", CANCELLED: "Cancelled"}

PRW, NMR, NMR_OT = "prw", "nmr", "nmr_ot"
BASIS_NAMES = {PRW: "Piece rate work", NMR: "Manpower (per man-day)", NMR_OT: "Manpower overtime (per hour)"}
UNIT_FOR = {NMR: "man-day", NMR_OT: "hour"}


SHIFT_HOURS = (8, 12)          # what one man-day of a manpower item can mean


def expiry_date(start: dt.date, validity_months: int) -> dt.date:
    """The last day the work order is valid: `validity_months` calendar months from the start date, less a day."""
    months = start.month - 1 + validity_months
    year, month = start.year + months // 12, months % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return dt.date(year, month, day) - dt.timedelta(days=1)


def shown_status(status: str, expiry: Optional[dt.date], today: dt.date) -> str:
    """The status as people see it: an active work order past its validity shows as expired."""
    if status == ACTIVE and expiry is not None and today > expiry:
        return EXPIRED
    return status


def days_to_expiry(expiry: Optional[dt.date], today: dt.date) -> Optional[int]:
    return None if expiry is None else (expiry - today).days


def amount(quantity, rate) -> Decimal:
    """One item's amount, in rupees to 2 decimals. Half a paisa rounds up, as on a bill."""
    return (Decimal(str(quantity)) * Decimal(str(rate))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def total(items: Iterable[dict]) -> Decimal:
    """The value of a work order: the sum of its items."""
    return sum((amount(i["quantity"], i["rate"]) for i in items), Decimal("0.00"))


def check_items(items: list[dict]) -> None:
    """The rules a set of items must meet before the work order can be submitted."""
    if not items:
        raise RuleError("Add at least one item")
    seen_sub, seen = set(), {NMR: set(), NMR_OT: set()}
    for n, i in enumerate(items, 1):
        if Decimal(str(i["quantity"])) <= 0:
            raise RuleError("Item %d: quantity must be more than zero" % n)
        if Decimal(str(i["rate"])) <= 0:
            raise RuleError("Item %d: rate must be more than zero" % n)
        if i["basis"] == PRW:
            if i["sub_head_id"] in seen_sub:
                raise RuleError("Item %d: this sub-head is already on the work order" % n)
            seen_sub.add(i["sub_head_id"])
        else:
            if i["labour_category_id"] in seen[i["basis"]]:
                raise RuleError("Item %d: this labour category already has %s item" % (n, "a manpower" if i["basis"] == NMR else "an overtime"))
            seen[i["basis"]].add(i["labour_category_id"])
    missing = seen[NMR_OT] - seen[NMR]
    if missing:
        raise RuleError("An overtime item needs a manpower item for the same labour category")


def can_edit(status: str) -> bool:
    return status == DRAFT


def check_can_submit(status: str) -> None:
    if status != DRAFT:
        raise RuleError("Only a draft work order can be submitted (this one is %s)" % STATUS_NAMES[status].lower())


def check_can_decide(status: str) -> None:
    if status != PENDING:
        raise RuleError("This work order is not waiting for approval")


def check_can_cancel(status: str, has_number: bool, has_records: bool) -> None:
    """A work order can be cancelled only while no attendance, advance or bill exists against it."""
    if status in (CLOSED, CANCELLED):
        raise RuleError("This work order is already %s" % STATUS_NAMES[status].lower())
    if status == DRAFT and not has_number:
        raise RuleError("A draft that was never submitted is deleted, not cancelled")
    if has_records:
        raise RuleError("Labour, an advance or a bill has been recorded against this work order, so it cannot be cancelled")


def can_assign_engineers(status: str) -> bool:
    return status in (DRAFT, PENDING, ACTIVE)
