"""Counting labour. One rule, used everywhere a headcount becomes man-days:

    man-days = full-day count + 0.5 x half-day count

A vendor's own piece rate workers (PRW) and the workers it gives on daily wages (NMR) are counted
separately and never mixed: NMR man-days are billed, PRW man-days are not.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Iterable

HALF = Decimal("0.5")
ZERO = Decimal("0")


def man_days(full, half) -> Decimal:
    return Decimal(int(full or 0)) + HALF * Decimal(int(half or 0))


def line_totals(line: dict) -> dict:
    """PRW and NMR man-days, overtime hours and the number of people in one line."""
    prw = man_days(line.get("prw_full"), line.get("prw_half"))
    nmr = man_days(line.get("nmr_full"), line.get("nmr_half"))
    heads = sum(int(line.get(k) or 0) for k in ("prw_full", "prw_half", "nmr_full", "nmr_half"))
    return {"prw": prw, "nmr": nmr, "total": prw + nmr, "ot_hours": Decimal(str(line.get("nmr_ot_hours") or 0)), "headcount": heads}


def totals(lines: Iterable[dict]) -> dict:
    """The same figures added over many lines (an entry, a vendor's day, a project's day)."""
    out = {"prw": ZERO, "nmr": ZERO, "total": ZERO, "ot_hours": ZERO, "headcount": 0}
    for line in lines:
        t = line_totals(line)
        for k in out:
            out[k] += t[k]
    return out


def has_any(line: dict) -> bool:
    """True when the line records at least one worker or some overtime."""
    t = line_totals(line)
    return t["headcount"] > 0 or t["ot_hours"] > 0
