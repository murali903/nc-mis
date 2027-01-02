"""Reading values that came from a form. Every function either returns a clean value or refuses with a
message a user can act on; none lets a wrong type through to the database or fails with a server error."""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

from .. import core
from ..core import clean, parse_date
from ..domain.model import RuleError

MAX_MONEY = Decimal("999999999999.99")          # what NUMERIC(14,2) holds
MAX_QUANTITY = Decimal("99999999999.999")       # what NUMERIC(14,3) holds


def text(v, label: str, limit: int = 200, required: bool = False) -> str | None:
    """Short text, trimmed. None when empty, unless it is required."""
    if v is None or v == "":
        v = None
    elif not isinstance(v, str):
        raise RuleError("%s must be text" % label)
    else:
        v = clean(v) or None
    if v is None:
        if required:
            raise RuleError("%s is required" % label)
        return None
    if len(v) > limit:
        raise RuleError("%s is too long (%d characters at most)" % (label, limit))
    return v


def date(v, label: str) -> str | None:
    """Optional date as YYYY-MM-DD."""
    if v is None or v == "":
        return None
    if not isinstance(v, str):
        raise RuleError("%s is not a valid date" % label)
    v = v.strip()
    if len(v) != 10 or not v.isascii():
        raise RuleError("%s is not a valid date" % label)
    try:
        return parse_date(v, label).isoformat()
    except RuleError:
        raise RuleError("%s is not a valid date" % label)


def _number(v, label: str) -> Decimal:
    if isinstance(v, bool) or not isinstance(v, (int, float, str, Decimal)):
        raise RuleError("%s must be a number" % label)
    return core.num(v, label)


def money(v, label: str) -> Decimal:
    """A rupee amount, zero or more, to 2 decimals."""
    d = _number(v, label)
    if d < 0:
        raise RuleError("%s cannot be negative" % label)
    if d > MAX_MONEY:
        raise RuleError("%s is too large" % label)
    return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def quantity(v, label: str) -> Decimal:
    """A quantity, zero or more, to 3 decimals."""
    d = _number(v, label)
    if d < 0:
        raise RuleError("%s cannot be negative" % label)
    if d > MAX_QUANTITY:
        raise RuleError("%s is too large" % label)
    return d.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def percent(v, label: str) -> Decimal | None:
    """An optional percentage from 0 to 100, to 2 decimals."""
    if v is None or v == "":
        return None
    d = _number(v, label)
    if d < 0 or d > 100:
        raise RuleError("%s must be between 0 and 100" % label)
    return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def whole(v, label: str, low: int = 0, high: int = 100000) -> int:
    """A whole number within a range."""
    d = _number(v, label)
    if d != d.to_integral_value():
        raise RuleError("%s must be a whole number" % label)
    if d < low or d > high:
        raise RuleError("%s must be between %d and %d" % (label, low, high))
    return int(d)


def choice(v, options, label: str) -> str:
    """One of a fixed set of values."""
    if not isinstance(v, str) or v not in options:
        raise RuleError("Choose a valid %s" % label)
    return v


def flag(v) -> bool:
    """A tick box. Only a real true counts."""
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return v is True or (isinstance(v, int) and not isinstance(v, bool) and v == 1)


def ident(v, label: str) -> str:
    """The id of another record."""
    if not isinstance(v, str) or not v.strip():
        raise RuleError("Choose %s" % label)
    return v.strip()


PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
GSTIN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")
IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")


def mobile(v, label: str = "Mobile number") -> str:
    """A 10-digit Indian mobile number. Spaces, dashes and a leading +91 or 0 are accepted and removed."""
    raw = text(v, label, 20, required=True)
    digits = re.sub(r"[\s\-()]", "", raw)
    digits = re.sub(r"^(\+91|91|0)(?=\d{10}$)", "", digits)
    if not re.fullmatch(r"[6-9]\d{9}", digits):
        raise RuleError("%s must be a 10-digit mobile number" % label)
    return digits


def pattern(v, regex: re.Pattern, label: str, example: str) -> str | None:
    """Optional code in a fixed format (PAN, GSTIN, IFSC), upper-cased."""
    raw = text(v, label, 30)
    if raw is None:
        return None
    raw = raw.upper().replace(" ", "")
    if not regex.fullmatch(raw):
        raise RuleError("%s is not valid (it looks like %s)" % (label, example))
    return raw


def db_num(d: Decimal | None) -> str | None:
    """A Decimal as the database driver takes it for a NUMERIC column, on SQLite and Postgres alike."""
    return None if d is None else str(d)


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def nice_date(value) -> str:
    """A stored date (2026-12-06) the way the screens show it (6 Dec 2026), for messages and notices."""
    try:
        y, m, d = (int(x) for x in str(value)[:10].split("-"))
        return "%d %s %d" % (d, _MONTHS[m - 1], y)
    except (ValueError, IndexError, TypeError):
        return str(value or "")
