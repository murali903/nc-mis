"""Shared plumbing for the services: sign-in, who is acting, numbering, the
timeline, notifications and the business-event log."""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Optional

from . import db
from .domain import numbering
from .domain.hierarchy import Members
from .domain.model import Member, RuleError


class NotFound(RuleError):
    pass


class Forbidden(RuleError):
    pass


# --------------------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
    return salt.hex() + "$" + digest.hex()


def check_password(password: str, stored: str) -> bool:
    try:
        salt, digest = stored.split("$")
        test = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 120_000)
        return hmac.compare_digest(test.hex(), digest)
    except ValueError:
        return False


# --------------------------------------------------------------------------- context
@dataclass
class Ctx:
    conn: object
    row: dict
    members: Members

    @property
    def me(self) -> Member:
        return self.members[self.row["id"]]

    @property
    def id(self) -> str:
        return self.row["id"]

    @property
    def company_id(self) -> str:
        return self.row["company_id"]


def build_members(conn, company_id: str) -> Members:
    roles = {r["key"]: json.loads(r["permissions"]) for r in db.rows(conn, "SELECT * FROM roles WHERE company_id=?", (company_id,))}
    sites: dict[str, set] = {}
    for r in db.rows(conn, "SELECT ms.member_id, ms.site_id FROM member_sites ms JOIN members m ON m.id=ms.member_id WHERE m.company_id=?", (company_id,)):
        sites.setdefault(r["member_id"], set()).add(r["site_id"])
    out: Members = {}
    for m in db.rows(conn, "SELECT * FROM members WHERE company_id=?", (company_id,)):
        out[m["id"]] = Member(
            id=m["id"], company_id=m["company_id"], name=m["name"], role=m["role_key"],
            permissions=frozenset(roles.get(m["role_key"], [])), reports_to=m["reports_to"],
            po_limit=None if m["po_unlimited"] else Decimal(str(m["po_limit"] or 0)),
            site_ids=frozenset(sites.get(m["id"], set())), active=bool(m["active"]),
        )
    return out


def make_ctx(conn, member_id: str) -> Ctx:
    r = db.row(conn, "SELECT * FROM members WHERE id=?", (member_id,))
    if not r:
        raise NotFound("User not found")
    return Ctx(conn, r, build_members(conn, r["company_id"]))


def login(conn, email: str, password: str) -> str:
    r = db.row(conn, "SELECT * FROM members WHERE lower(email)=lower(?)", ((email or "").strip(),))
    if not r or not check_password(password or "", r["password_hash"]):
        raise RuleError("Email or password is not correct")
    if not r["active"]:
        raise Forbidden("This account has been deactivated. Ask the admin.")
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions(token, member_id) VALUES (?,?)", (token, r["id"]))
    return token


# Who is signed in changes rarely, and finding out costs five round trips to the database. It is remembered
# for a minute and forgotten at once whenever anything is written (people, roles, sites or sessions may have changed).
_WHO: dict = {}
_GEN = [0]


def forget_who() -> None:
    _GEN[0] += 1
    _WHO.clear()


def ctx_for_token(conn, token: str) -> Ctx:
    import time
    hit = _WHO.get(token)
    if hit and hit[0] == _GEN[0] and time.time() - hit[1] < 60:
        return Ctx(conn, hit[2], hit[3])
    gen = _GEN[0]
    ctx = _ctx_for_token(conn, token)
    _WHO[token] = (gen, time.time(), ctx.row, ctx.members)
    return ctx


db.AFTER_WRITE.append(forget_who)


def _ctx_for_token(conn, token: str) -> Ctx:
    s = db.row(conn, "SELECT member_id FROM sessions WHERE token=?", (token,))
    if not s:
        raise Forbidden("Please sign in again")
    ctx = make_ctx(conn, s["member_id"])
    if not ctx.row["active"]:
        raise Forbidden("This account has been deactivated")
    return ctx


# --------------------------------------------------------------------------- helpers
_IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def ist() -> dt.datetime:
    """Current time in India, without a time zone attached (for India-date checks and labels)."""
    return dt.datetime.now(_IST).replace(tzinfo=None)


def now() -> str:
    """Every stored time is UTC, in the same form as the database default; screens convert to India time."""
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def to_ist(stamp) -> Optional[dt.datetime]:
    """A stored UTC time as India time."""
    if not stamp:
        return None
    try:
        d = dt.datetime.fromisoformat(str(stamp).replace(" ", "T")[:19])
    except ValueError:
        return None
    return d + dt.timedelta(hours=5, minutes=30)


def today() -> dt.date:
    """Date checks (past required date, future bill date) use the date in India."""
    return ist().date()


def num(v, label: str = "") -> Decimal:
    if v is None or v == "":
        return Decimal(0)
    try:
        d = Decimal(str(v).strip())
    except Exception:
        raise RuleError("%s must be a number" % (label or ("'%s'" % str(v)[:20])))
    if not d.is_finite():
        raise RuleError("%s must be a number" % (label or "The value"))
    return d


def qty3(v, label: str = "Quantity") -> Decimal:
    """Quantities are kept to 3 decimals."""
    return num(v, label).quantize(Decimal("0.001"))


def money2(v, label: str = "Amount") -> Decimal:
    """Money is kept to 2 decimals."""
    return num(v, label).quantize(Decimal("0.01"))


def money(v) -> float:
    return float(round(Decimal(str(v or 0)), 2))


def parse_date(s: Optional[str], what: str) -> dt.date:
    try:
        return dt.date.fromisoformat((s or "")[:10])
    except ValueError:
        raise RuleError("%s is required (a valid date)" % what)


def setting(conn, company_id: str, key: str, default: str = "0") -> str:
    r = db.row(conn, "SELECT value FROM settings WHERE company_id=? AND key=?", (company_id, key))
    return r["value"] if r else default


def need(ctx: Ctx, permission: str, what: str = "do this") -> None:
    if not ctx.me.can(permission):
        raise Forbidden("Your role is not allowed to %s" % what)


def get_or_404(conn, table: str, id_: str, company_id: str, label: str) -> dict:
    r = db.row(conn, "SELECT * FROM %s WHERE id=? AND company_id=?" % table, (id_, company_id))
    if not r:
        raise NotFound("%s not found" % label)
    return r


def next_number(conn, company_id: str, doc_type: str, place_id: str, on: Optional[dt.date] = None) -> str:
    """Takes the next number from the counter inside the caller's transaction."""
    on = on or today()
    company = db.row(conn, "SELECT code FROM companies WHERE id=?", (company_id,))
    table = "offices" if numbering.DOC_TYPES[doc_type] == "office" else "sites"
    place = db.row(conn, "SELECT code FROM %s WHERE id=?" % table, (place_id,))
    key = numbering.counter_key(company["code"], doc_type, place["code"], on)
    conn.execute("INSERT INTO counters(key, value) VALUES (?,0) ON CONFLICT(key) DO NOTHING", (key,))
    conn.execute("UPDATE counters SET value=value+1 WHERE key=?", (key,))
    seq = conn.execute("SELECT value FROM counters WHERE key=?", (key,)).fetchone()[0]
    return numbering.format_number(company["code"], doc_type, place["code"], on, seq)


def next_lp_number(conn, on: Optional[dt.date] = None) -> str:
    on = on or today()
    key = "LP-%d" % on.year
    conn.execute("INSERT INTO counters(key, value) VALUES (?,0) ON CONFLICT(key) DO NOTHING", (key,))
    conn.execute("UPDATE counters SET value=value+1 WHERE key=?", (key,))
    seq = conn.execute("SELECT value FROM counters WHERE key=?", (key,)).fetchone()[0]
    return "LP-%d-%05d" % (on.year, seq)


def log(conn, etype: str, eid: str, actor: Optional[str], action: str, remarks: Optional[str] = None) -> None:
    conn.execute("INSERT INTO timeline(entity_type, entity_id, at, actor_id, action, remarks) VALUES (?,?,?,?,?,?)",
                 (etype, eid, now(), actor, action, remarks or None))


def notify(conn, member_ids: Iterable[Optional[str]], text: str, link: str, skip: Optional[str] = None) -> None:
    for mid in {m for m in member_ids if m and m != skip}:
        active = db.row(conn, "SELECT active FROM members WHERE id=?", (mid,))
        if active and active["active"]:
            conn.execute("INSERT INTO notifications(member_id, text, link, at) VALUES (?,?,?,?)", (mid, text, link, now()))


def audit(ctx: "Ctx", what: str, entity_type: str, entity_id: str, **changes) -> None:
    """An administration change, recorded in the activity log with who, when, and old and new values."""
    emit(ctx, "admin." + what, entity_type, entity_id, ctx.id, ctx.company_id, **changes)


def emit(ctx_or_conn, etype: str, entity_type: str, entity_id: str, actor: Optional[str], company_id: str, **payload) -> None:
    conn = getattr(ctx_or_conn, "conn", ctx_or_conn)
    conn.execute("INSERT INTO events(company_id, at, type, entity_type, entity_id, actor_id, payload) VALUES (?,?,?,?,?,?,?)",
                 (company_id, now(), etype, entity_type, entity_id, actor, json.dumps(payload, default=str)))


def json_list(s) -> list:
    try:
        return list(json.loads(s or "[]"))
    except ValueError:
        return []


def add_involved(conn, table: str, id_: str, member_id: str) -> None:
    r = db.row(conn, "SELECT involved FROM %s WHERE id=?" % table, (id_,))
    cur = json_list(r["involved"])
    if member_id not in cur:
        cur.append(member_id)
        conn.execute("UPDATE %s SET involved=? WHERE id=?" % table, (json.dumps(cur), id_))


def members_with(ctx: Ctx, permission: str) -> list:
    return [m.id for m in ctx.members.values() if m.can(permission)]


def clean(s) -> str:
    """Text from a form, trimmed. Numbers are taken as their text; lists and objects are not text and count as empty."""
    if s is None or isinstance(s, (list, dict, tuple, set)):
        return ""
    if isinstance(s, bool):
        return ""
    return str(s).strip()


def rows_in(raw, label: str = "items", limit: int = 200) -> list[dict]:
    """A list of lines from a form. Anything else is refused with a message instead of failing."""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or not all(isinstance(x, dict) for x in raw):
        raise RuleError("The %s were not sent in the expected form. Reload the page and try again." % label)
    if len(raw) > limit:
        raise RuleError("At most %d %s at a time" % (limit, label))
    return raw


def ids_in(raw, label: str = "records") -> list[str]:
    """A list of record ids from a form."""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or not all(isinstance(x, (str, int)) for x in raw):
        raise RuleError("The %s were not sent in the expected form. Reload the page and try again." % label)
    return [str(x) for x in raw][:500]


def text(s, label: str, limit: int = 500) -> str:
    """Trimmed text no longer than the limit."""
    v = clean(s)
    if len(v) > limit:
        raise RuleError("%s is too long (at most %d characters)" % (label, limit))
    return v


def req(s, label: str) -> str:
    v = clean(s)
    if not v:
        raise RuleError("%s is required" % label)
    return v


def qty(v, label: str) -> Decimal:
    try:
        d = Decimal(str(v))
    except Exception:
        raise RuleError("%s must be a number" % label)
    return d


def inr(v) -> str:
    """Indian digit grouping: 1,69,920.00"""
    s = "%.2f" % float(v or 0)
    whole, frac = s.split(".")
    neg = whole.startswith("-")
    whole = whole.lstrip("-")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:]); head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return ("-" if neg else "") + whole + "." + frac
