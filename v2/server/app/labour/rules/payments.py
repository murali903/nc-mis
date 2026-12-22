"""The weekly payment list and advances: the arithmetic and the rules, with no database.

    recommended amount = man-days in the period / working days per week x weekly advance per person

rounded to the nearest Rs 100. Example from the requirements: 54 man-days, 6 working days, Rs 1,500
per person = 9 persons x 1,500 = Rs 13,500.

A list goes  draft -> PM approved -> approved (final, by the Managing Partner).  Every amount paid
through a list is an advance against the work order (type 1); a bulk payment outside the list is an
ad hoc advance (type 2). Only paid advances count as outstanding.
"""
from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from ...domain.model import RuleError

DRAFT, PM_APPROVED, APPROVED = "draft", "pm_approved", "approved"
STATUS_NAMES = {DRAFT: "Draft", PM_APPROVED: "Approved by PM, waiting for final approval", APPROVED: "Approved"}
REQUESTED, ADV_APPROVED, REJECTED, PAID = "requested", "approved", "rejected", "paid"
ADVANCE_STATUS_NAMES = {REQUESTED: "Waiting for approval", ADV_APPROVED: "Approved, to be paid", REJECTED: "Rejected", PAID: "Paid"}
KIND_NAMES = {1: "Weekly list", 2: "Ad hoc"}
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
HUNDRED = Decimal(100)
BILL_WARNING_WEEKS = 4
PAID_WARNING_PCT = 90


def persons(man_days, working_days: int) -> Decimal:
    """Equivalent persons: man-days / working days per week, to two places."""
    return (Decimal(str(man_days)) / Decimal(working_days)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def recommended(man_days, working_days: int, rate_per_person) -> Decimal:
    """Rounded to the nearest Rs 100 (a half goes up)."""
    exact = Decimal(str(man_days)) / Decimal(working_days) * Decimal(str(rate_per_person or 0))
    return (exact / HUNDRED).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * HUNDRED


def next_period(last_end: Optional[dt.date], first_day: Optional[dt.date], today: dt.date, week_start: str) -> tuple[dt.date, dt.date]:
    """The period of the next list. It starts the day after the last list ended (or, for the first list, on the
    first day with labour) and runs to the end of that payment week, or to today if the week is not over.
    Periods never overlap and never leave a gap."""
    start = last_end + dt.timedelta(days=1) if last_end else first_day
    if start is None:
        raise RuleError("No labour has been entered on this project yet, so there is nothing to pay")
    if start > today:
        raise RuleError("The last list already covers up to %s. The next one can be made from %s." % (last_end.isoformat(), start.isoformat()))
    week_end = (WEEKDAYS.index(week_start) - 1) % 7                    # the day before the week starts: Thursday for a Friday week
    end = start + dt.timedelta(days=(week_end - start.weekday()) % 7)
    return start, min(end, today)


def check_row(recommended_amount: Decimal, actual_amount: Decimal, remarks: Optional[str], hold: bool, hold_reason: Optional[str]) -> None:
    if hold:
        if not hold_reason:
            raise RuleError("Say why this row is on hold")
        return
    if actual_amount < 0:
        raise RuleError("The amount cannot be negative")
    if actual_amount != recommended_amount and not remarks:
        raise RuleError("Remarks are needed when the amount differs from the recommended amount")


def payable(actual_amount, hold) -> Decimal:
    return Decimal(0) if hold else Decimal(str(actual_amount))


def check_within_value(label: str, committed: Decimal, this_payment: Decimal, wo_value: Decimal) -> None:
    """Payments on a work order (paid, plus approved and not yet paid, plus this one) may not pass its value."""
    if this_payment > 0 and committed + this_payment > wo_value:
        raise RuleError("%s: this payment would take the total paid to Rs. %s, above the work order value of Rs. %s. Reduce it, hold it, or revise the work order."
                        % (label, _inr(committed + this_payment), _inr(wo_value)))


def _inr(d: Decimal) -> str:
    return "{:,.2f}".format(d)


def can_edit_rows(status: str, is_preparer: bool, is_final: bool) -> bool:
    """The QS or PM edits a draft; the Managing Partner edits at final approval."""
    return (status == DRAFT and is_preparer) or (status == PM_APPROVED and is_final)


def weeks_since(day: Optional[dt.date], today: dt.date) -> Optional[int]:
    return None if day is None else max(0, (today - day).days // 7)


def paid_pct(paid, wo_value) -> Optional[float]:
    v = Decimal(str(wo_value or 0))
    return None if v <= 0 else float((Decimal(str(paid or 0)) * 100 / v).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
