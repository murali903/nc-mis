"""Sign-in identity and self-service: usernames, sign-up requests, password reset requests, profile."""
from __future__ import annotations

import re
import time

from . import db
from .core import Ctx, Forbidden, check_password, clean, hash_password, notify
from .domain import model
from .domain.model import RuleError

USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,29}$")
_FAILS: dict[str, list[float]] = {}
MAX_FAILS, WINDOW = 6, 600  # six wrong passwords in ten minutes from one address pauses sign-in from there
MAX_FAILS_ACCOUNT = 30      # thirty from anywhere pauses that account, so trying many addresses does not help a guesser


def email_ok(email: str) -> str:
    e = clean(email).lower()
    if len(e) > 200 or e.count("@") != 1 or not e.split("@")[0] or "." not in e.split("@")[-1] or e.endswith(".") or " " in e:
        raise RuleError("Enter a valid email address")
    return e


def username_ok(u, member_id: str | None = None, conn=None) -> str | None:
    u = clean(u).lower()
    if not u:
        return None
    if not USERNAME.match(u):
        raise RuleError("A username is 3 to 30 characters: letters, numbers, dot, dash or underscore, starting with a letter or number")
    if "@" in u:
        raise RuleError("A username cannot contain @")
    if conn is not None and db.row(conn, "SELECT 1 FROM members WHERE lower(username)=? AND id<>?", (u, member_id or "")):
        raise RuleError("That username is already taken")
    return u


def password_ok(p: str) -> str:
    p = p if isinstance(p, str) else ""
    if len(p) > 200:
        raise RuleError("The password is too long")
    if len(p) < 8:
        raise RuleError("The password must be at least 8 characters")
    if not (re.search(r"[A-Za-z]", p) and re.search(r"\d", p)):
        raise RuleError("The password must contain at least one letter and one number")
    return p


def _throttle(key: str, limit: int = MAX_FAILS) -> None:
    now = time.time()
    hits = [t for t in _FAILS.get(key, []) if now - t < WINDOW]
    _FAILS[key] = hits
    if len(hits) >= limit:
        raise Forbidden("Too many unsuccessful attempts. Please wait a few minutes and try again.")


def find_by_identifier(conn, identifier: str):
    ident = clean(identifier).lower()
    if not ident:
        return None
    return db.row(conn, "SELECT * FROM members WHERE lower(email)=? OR lower(username)=?", (ident, ident))


def login(conn, identifier: str, password: str, addr: str = "") -> str:
    import secrets
    # Throttled per account and address, so someone who knows an email cannot lock that person out from elsewhere.
    who = clean(identifier).lower()
    key = who + "|" + (addr or "")
    _throttle(key)
    _throttle("*" + who, MAX_FAILS_ACCOUNT)
    r = find_by_identifier(conn, identifier)
    if not r or not check_password(password if isinstance(password, str) else "", r["password_hash"]):
        _FAILS.setdefault(key, []).append(time.time())
        _FAILS.setdefault("*" + who, []).append(time.time())
        raise RuleError("The email or username, or the password, is not correct")
    _FAILS.pop(key, None)
    if r["signup_pending"]:
        raise Forbidden("Your account is waiting for approval by an administrator. You will be able to sign in once it is approved.")
    if not r["active"]:
        raise Forbidden("This account has been deactivated. Please contact your administrator.")
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions(token, member_id) VALUES (?,?)", (token, r["id"]))
    return token


def _admins(conn, company_id: str) -> list[str]:
    from .core import build_members
    return [m.id for m in build_members(conn, company_id).values() if m.active and m.can(model.ADMIN)]


def signup(conn, data: dict) -> dict:
    """Creates an account request. It cannot sign in until an administrator approves it. New accounts get the
    least-privileged role and no sites; the administrator sets the role, reporting line and sites on approval."""
    name = clean(data.get("name"))
    if len(name) < 2:
        raise RuleError("Enter your full name")
    email = email_ok(data.get("email"))
    username = username_ok(data.get("username"), None, conn)
    password = password_ok(data.get("password"))
    if data.get("password") != data.get("confirm", data.get("password")):
        raise RuleError("The two passwords do not match")
    if db.row(conn, "SELECT 1 FROM members WHERE lower(email)=?", (email,)):
        raise RuleError("An account with this email already exists. Try signing in, or ask your administrator to reset your password.")
    company = db.row(conn, "SELECT id FROM companies ORDER BY code LIMIT 1")
    role = db.row(conn, "SELECT key FROM roles WHERE company_id=? ORDER BY CASE WHEN key='site_engineer' THEN 0 ELSE 1 END, key LIMIT 1", (company["id"],))
    mid = db.new_id()
    conn.execute("INSERT INTO members(id, company_id, name, email, phone, password_hash, role_key, active, signup_pending, username) VALUES (?,?,?,?,?,?,?,0,1,?)",
                 (mid, company["id"], name, email, clean(data.get("phone")) or None, hash_password(password), role["key"], username))
    notify(conn, _admins(conn, company["id"]), "%s asked for an account. Review the request, set their role, reporting line and sites, and approve it." % name, "#/admin/people")
    return {"pending": True, "user_id": mid}


def request_reset(conn, identifier: str) -> dict:
    """There is no mail server, so a reset request is routed to the administrators, who set a temporary password."""
    r = find_by_identifier(conn, identifier)
    if r and r["active"] and not r["signup_pending"]:
        notify(conn, _admins(conn, r["company_id"]), "%s asked for a password reset" % r["name"], "#/admin/people")
    return {"ok": True}


def update_profile(ctx: Ctx, data: dict) -> dict:
    fields, args = [], []
    if "name" in data:
        n = clean(data["name"])
        if len(n) < 2:
            raise RuleError("Enter your full name")
        fields.append("name=?"); args.append(n)
    if "phone" in data:
        fields.append("phone=?"); args.append(clean(data["phone"]) or None)
    if "username" in data:
        fields.append("username=?"); args.append(username_ok(data["username"], ctx.id, ctx.conn))
    if "email" in data:
        e = email_ok(data["email"])
        if e != (ctx.row["email"] or "").lower():
            if not check_password(data.get("current_password") or "", ctx.row["password_hash"]):
                raise RuleError("Enter your current password to change your email address")
            if db.row(ctx.conn, "SELECT 1 FROM members WHERE lower(email)=? AND id<>?", (e, ctx.id)):
                raise RuleError("Someone else already uses this email address")
            fields.append("email=?"); args.append(e)
    if fields:
        ctx.conn.execute("UPDATE members SET %s WHERE id=?" % ", ".join(fields), args + [ctx.id])
    return {"ok": True}


def change_password(ctx: Ctx, current: str, new: str) -> dict:
    if not check_password(current or "", ctx.row["password_hash"]):
        raise RuleError("Your current password is not correct")
    password_ok(new)
    if new == current:
        raise RuleError("Choose a password different from the current one")
    ctx.conn.execute("UPDATE members SET password_hash=?, must_change_password=0 WHERE id=?", (hash_password(new), ctx.id))
    return {"ok": True}
