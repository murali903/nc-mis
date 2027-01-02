"""RA bills: the arithmetic and the rules, with no database (requirements section 8).

    A  gross value of work this bill    Part A + Part B + Part C
    B  GST                              A x vendor GST rate, if GST registered
    C  bill total                       A + B
    D  SD retention                     A x SD percentage of the work order
    E  TDS                              A x vendor TDS rate
    F  advance recovery                 all advance outstanding by default; can be lowered
    G  debit recoveries                 sum of the debit lines
       net payable                      C - D - E - F - G

Example from the requirements: gross 2,00,000, no GST, SD 5% = 10,000, TDS 1% = 2,000, advance recovered
1,20,000, debits 3,000: net payable 65,000.

Recovery is never more than the advance outstanding and is capped so that the net payable does not go
below zero. On a final bill the cap is lifted, all of the outstanding advance is recovered whatever was
asked for, and a negative net is "recoverable from the vendor".
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from ...domain.model import RuleError

DRAFT, SUBMITTED, CERTIFIED, APPROVED = "draft", "submitted", "certified", "approved"
STATUS_NAMES = {DRAFT: "Draft", SUBMITTED: "Submitted, waiting for the project manager", CERTIFIED: "Certified, waiting for final approval", APPROVED: "Approved"}
OPEN = (DRAFT, SUBMITTED, CERTIFIED)
DEBIT_CATEGORIES = {"material_wastage": "Material wastage", "tools_and_tackle": "Tools and tackle", "rework": "Rework", "penalty": "Penalty", "other": "Other"}
PAY_NAMES = {"unpaid": "To be paid", "part": "Part paid", "paid": "Paid", "none": "Nothing to pay", "owed": "Vendor owes money"}
ZERO = Decimal(0)
CENT = Decimal("0.01")


def money(x) -> Decimal:
    return Decimal(str(x or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def pct_of(amount: Decimal, pct) -> Decimal:
    return (amount * Decimal(str(pct or 0)) / Decimal(100)).quantize(CENT, rounding=ROUND_HALF_UP)


def compute(gross, gst_rate, gst_registered: bool, sd_pct, tds_rate, advance_outstanding, recovery_asked: Optional[Decimal], debits, is_final: bool) -> dict:
    """Every line of the bill computation. Raises when the recovery asked for is more than is allowed."""
    a = money(gross)
    b = pct_of(a, gst_rate) if gst_registered else ZERO
    c = a + b
    d = pct_of(a, sd_pct)
    e = pct_of(a, tds_rate)
    g = money(debits)
    outstanding = max(ZERO, money(advance_outstanding))
    before = c - d - e - g
    most = outstanding if is_final else min(outstanding, max(ZERO, before))
    if recovery_asked is None or is_final:                        # a final bill always recovers everything outstanding
        f = most
    else:
        f = money(recovery_asked)
        if f < 0:
            raise RuleError("Advance recovery cannot be negative")
        if f > outstanding:
            raise RuleError("Advance recovery cannot be more than the advance outstanding (Rs. %s)" % fmt(outstanding))
        if f > most:
            raise RuleError("Advance recovery is capped at Rs. %s so that the net payable does not go below zero" % fmt(most))
    net = before - f
    if net < 0 and not is_final:
        raise RuleError("The debits and deductions are more than the value of this bill. Reduce the debits, or mark it as the final bill.")
    return {"gross_amount": a, "gst_amount": b, "bill_total": c, "sd_amount": d, "tds_amount": e, "recovery_amount": f, "recovery_max": most, "debit_amount": g, "net_payable": net,
            "recoverable_from_vendor": -net if net < 0 else ZERO}


def fmt(d: Decimal) -> str:
    return "{:,.2f}".format(d)


def check_prw_quantity(name: str, previous: Decimal, this: Decimal, wo_quantity: Decimal, tolerance_pct) -> None:
    """A negative quantity corrects earlier over-measurement, as long as the cumulative stays at or above zero.
    The cumulative cannot pass the work order quantity plus the billing tolerance."""
    cumulative = previous + this
    if cumulative < 0:
        raise RuleError("%s: the cumulative quantity cannot go below zero" % name)
    limit = wo_quantity * (Decimal(100) + Decimal(str(tolerance_pct or 0))) / Decimal(100)
    if this > 0 and cumulative > limit:
        raise RuleError("%s: cumulative quantity %s is more than the work order allows (%s). Revise the work order first." % (name, q(cumulative), q(limit)))


def check_nmr_quantity(name: str, this: Decimal, available: Decimal, note: Optional[str]) -> None:
    """Filled from the approved DLRs. It can be reduced with a remark, never increased."""
    if this < 0:
        raise RuleError("%s: quantity cannot be negative" % name)
    if this > available:
        raise RuleError("%s: only %s is recorded in the approved daily labour reports and not yet billed" % (name, q(available)))
    if this < available and not note:
        raise RuleError("%s: say why the quantity is less than the daily labour reports show (%s)" % (name, q(available)))


def q(d: Decimal) -> str:
    s = "{:,.3f}".format(d)
    return s.rstrip("0").rstrip(".") if "." in s else s


def pay_status(net: Decimal, paid: Decimal) -> str:
    if net < 0:
        return "owed"                                             # a final bill where the vendor has to return money
    if net == 0:
        return "none"
    return "paid" if paid >= net else ("part" if paid > 0 else "unpaid")
