"""Administration: people and the reporting line, offices, sites, roles, vendors, settings."""
from __future__ import annotations

import json

from . import db
import re

from .core import (Ctx, NotFound, audit, build_members, clean, get_or_404, hash_password, log, need, notify, now, num, req)
from .domain import model, numbering
from .domain.hierarchy import chain_above, check_reporting_change, structure_problems
from .domain.model import RuleError

SETTING_KEYS = {"local_purchase_limit": "Local purchase limit (Rs.)", "default_gst": "Default GST on a PO line (%)"}


def _admin(ctx: Ctx) -> None:
    need(ctx, model.ADMIN, "manage the organisation")


def _validate_email(email: str) -> str:
    from .accounts import email_ok
    return email_ok(email)


def _limit(v, what: str) -> float:
    x = num(v, what)
    if x < 0:
        raise RuleError("%s cannot be negative" % what)
    return float(x.quantize(num("0.01")))


def _rights(m) -> tuple:
    """What decides who can approve what: role, limit, ceiling and reporting line."""
    return (m["role_key"], float(m["po_limit"] or 0), int(m["po_unlimited"] or 0), m["reports_to"], int(m["active"]))


def _tell_top(ctx: Ctx, text: str, link: str = "#/admin/people") -> None:
    """Changes to approval rights are told to everyone with no ceiling (the MD) and to the other administrators."""
    people = [m.id for m in ctx.members.values() if m.active and (m.po_limit is None and m.can(model.PO_APPROVE) or m.can(model.ADMIN))]
    notify(ctx.conn, people, text, link, skip=ctx.id)


# --------------------------------------------------------------------------- people
def _apply_sites(conn, member_id: str, company_id: str, site_ids) -> None:
    conn.execute("DELETE FROM member_sites WHERE member_id=?", (member_id,))
    from .core import ids_in
    for sid in ids_in(site_ids, "sites"):
        get_or_404(conn, "sites", sid, company_id, "Site")
        conn.execute("INSERT OR IGNORE INTO member_sites(member_id, site_id) VALUES (?,?)", (member_id, sid))


def create_user(ctx: Ctx, data: dict) -> dict:
    _admin(ctx)
    conn = ctx.conn
    name, email = req(data.get("name"), "Name"), _validate_email(data.get("email"))
    from .accounts import password_ok
    password = password_ok(data.get("password"))
    if db.row(conn, "SELECT 1 FROM members WHERE lower(email)=?", (email,)):
        raise RuleError("Someone with this email already exists")
    role = db.row(conn, "SELECT * FROM roles WHERE company_id=? AND key=?", (ctx.company_id, data.get("role_key")))
    if not role:
        raise RuleError("Choose a role")
    unlimited = 1 if data.get("po_unlimited") or (role["unlimited"] and "po_unlimited" not in data) else 0
    raw = data.get("po_limit")
    limit = _limit(role["default_po_limit"] or 0 if raw in (None, "") else raw, "The PO limit")
    mid = db.new_id()
    from .accounts import username_ok
    conn.execute("INSERT INTO members(id, company_id, name, email, phone, password_hash, role_key, po_limit, po_unlimited, username, must_change_password) VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                 (mid, ctx.company_id, name, email, clean(data.get("phone")) or None, hash_password(password), role["key"], limit, unlimited, username_ok(data.get("username"), None, conn)))
    _apply_sites(conn, mid, ctx.company_id, data.get("site_ids"))
    boss = clean(data.get("reports_to")) or None
    if boss:
        check_reporting_change(mid, boss, build_members(conn, ctx.company_id))
        conn.execute("UPDATE members SET reports_to=? WHERE id=?", (boss, mid))
    conn.execute("UPDATE members SET updated_at=? WHERE id=?", (now(), mid))
    audit(ctx, "user_created", "member", mid, name=name, email=email, role=role["key"], po_limit=None if unlimited else limit, reports_to=boss)
    perms = json.loads(role["permissions"])
    if model.PO_APPROVE in perms or model.ADMIN in perms:
        _tell_top(ctx, "%s added %s as %s%s" % (ctx.me.name, name, role["name"], ", with no PO ceiling" if unlimited else (", PO limit Rs. %s" % limit if limit else "")))
    return get_user(conn, mid)


def get_user(conn, mid: str) -> dict:
    m = db.row(conn, "SELECT id, company_id, name, email, phone, username, signup_pending, role_key, reports_to, po_limit, po_unlimited, active, updated_at FROM members WHERE id=?", (mid,))
    if not m:
        raise NotFound("User not found")
    m["site_ids"] = [r["site_id"] for r in db.rows(conn, "SELECT site_id FROM member_sites WHERE member_id=?", (mid,))]
    return m


def waiting_on(conn, member_id: str) -> list[str]:
    out = []
    for table in ("indents", "pos", "local_purchases"):
        out += [r["number"] or "a draft" for r in db.rows(conn, "SELECT number FROM %s WHERE waiting_on=? AND status='pending_approval'" % table, (member_id,))]
    return out


def _pass_work_up(ctx: Ctx, member_id: str) -> int:
    """A deactivated person's pending decisions move to the next person up who may take them. If nobody above
    can take one, the deactivation is refused so nothing is left waiting on someone who can no longer act."""
    members = build_members(ctx.conn, ctx.company_id)
    moved, stuck = 0, []
    for table, perm, etype in (("indents", model.INDENT_APPROVE, "indent"), ("pos", model.PO_APPROVE, "po"), ("local_purchases", model.INDENT_APPROVE, "lp")):
        for r in db.rows(ctx.conn, "SELECT * FROM %s WHERE waiting_on=? AND status='pending_approval'" % table, (member_id,)):
            value = num(r.get("total")) if "total" in r else 0
            target = next((b for b in chain_above(member_id, members) if b.can(perm) and (table != "pos" or b.covers(value))), None)
            if not target:
                stuck.append(r.get("number") or "a draft")
                continue
            if target:
                ctx.conn.execute("UPDATE %s SET waiting_on=? WHERE id=?" % table, (target.id, r["id"]))
                log(ctx.conn, etype, r["id"], ctx.id, "Passed to %s (the previous approver was deactivated)" % target.name)
                notify(ctx.conn, [target.id], "%s was passed to you" % (r.get("number") or "A document"), "#/%s/%s" % ({"indent": "indents", "po": "pos", "lp": "local"}[etype], r["id"]))
                moved += 1
    if stuck:
        raise RuleError("%d record(s) are waiting on this person and nobody above them can take them over: %s. "
                        "Change who they report to, or have the records decided first." % (len(stuck), ", ".join(stuck[:8])))
    return moved


def update_user(ctx: Ctx, mid: str, data: dict) -> dict:
    _admin(ctx)
    conn = ctx.conn
    cur = get_or_404(conn, "members", mid, ctx.company_id, "User")
    v = clean(str(data.get("version") or ""))
    if v and cur.get("updated_at") and v != str(cur["updated_at"]):
        raise RuleError("%s was changed by someone else after you opened this. Reload the page and make your change again." % cur["name"])
    before = _rights(cur)
    fields, args = [], []
    if "name" in data:
        fields.append("name=?"); args.append(req(data["name"], "Name"))
    if "email" in data:
        e = _validate_email(data["email"])
        if db.row(conn, "SELECT 1 FROM members WHERE lower(email)=? AND id<>?", (e, mid)):
            raise RuleError("Someone with this email already exists")
        fields.append("email=?"); args.append(e)
    if "phone" in data:
        fields.append("phone=?"); args.append(clean(data["phone"]) or None)
    if "username" in data:
        from .accounts import username_ok
        fields.append("username=?"); args.append(username_ok(data["username"], mid, conn))
    if "role_key" in data:
        role = db.row(conn, "SELECT * FROM roles WHERE company_id=? AND key=?", (ctx.company_id, data["role_key"]))
        if not role:
            raise RuleError("Choose a role")
        fields.append("role_key=?"); args.append(data["role_key"])
        # a new role brings its default limit unless a limit was set in the same save
        if data["role_key"] != cur["role_key"] and data.get("po_limit") in (None, "", 0, "0", float(cur["po_limit"] or 0)) and not data.get("po_unlimited"):
            data["po_limit"] = role["default_po_limit"] or 0
            if role["unlimited"] and "po_unlimited" not in data:
                data["po_unlimited"] = True
    if "po_limit" in data:
        fields.append("po_limit=?"); args.append(_limit(data["po_limit"], "The PO limit"))
    if "po_unlimited" in data:
        fields.append("po_unlimited=?"); args.append(1 if data["po_unlimited"] else 0)
    if data.get("password"):
        from .accounts import password_ok
        fields.append("password_hash=?"); args.append(hash_password(password_ok(data["password"])))
        fields.append("must_change_password=1")
        conn.execute("DELETE FROM sessions WHERE member_id=?", (mid,))
    if fields:
        conn.execute("UPDATE members SET %s WHERE id=?" % ", ".join(fields), args + [mid])
    if "site_ids" in data:
        _apply_sites(conn, mid, ctx.company_id, data["site_ids"])
    if "reports_to" in data:
        boss = clean(data["reports_to"]) or None
        if boss:
            check_reporting_change(mid, boss, build_members(conn, ctx.company_id))
        conn.execute("UPDATE members SET reports_to=? WHERE id=?", (boss, mid))
    if "active" in data and bool(data["active"]) != bool(cur["active"]):
        if not data["active"]:
            if mid == ctx.id:
                raise RuleError("You cannot deactivate yourself")
            conn.execute("UPDATE members SET active=0 WHERE id=?", (mid,))
            conn.execute("DELETE FROM sessions WHERE member_id=?", (mid,))
            _pass_work_up(ctx, mid)
        else:
            conn.execute("UPDATE members SET active=1, signup_pending=0 WHERE id=?", (mid,))
            if cur["signup_pending"]:
                notify(conn, [mid], "Your account has been approved. You can now use Navya Procure.", "#/")
    admins = [m for m in build_members(conn, ctx.company_id).values() if m.active and m.can(model.ADMIN)]
    if not admins:
        raise RuleError("At least one active administrator must remain")
    conn.execute("UPDATE members SET updated_at=? WHERE id=?", (now(), mid))
    after = _rights(db.row(conn, "SELECT * FROM members WHERE id=?", (mid,)))
    labels = ("role", "PO limit", "no ceiling", "reports to", "active")
    diff = {labels[i]: [before[i], after[i]] for i in range(len(labels)) if before[i] != after[i]}
    other = {k: data[k] for k in ("name", "email", "phone", "username", "site_ids") if k in data}
    if data.get("password"):
        other["password"] = "reset"
    audit(ctx, "user_updated", "member", mid, name=cur["name"], changes=diff, other=other)
    if diff:
        nm = lambda x: (ctx.members[x].name if x in ctx.members else x) if x else "nobody"
        words = []
        for k, (o, n) in diff.items():
            if k == "reports to":
                o, n = nm(o), nm(n)
            words.append("%s %s to %s" % (k, o, n))
        _tell_top(ctx, "%s changed %s: %s" % (ctx.me.name, cur["name"], "; ".join(words)))
    return get_user(conn, mid)


def delete_user(ctx: Ctx, mid: str) -> dict:
    """Removes a person who never did anything in the system (a mistaken entry). Anyone with history is deactivated instead."""
    _admin(ctx)
    conn = ctx.conn
    m = get_or_404(conn, "members", mid, ctx.company_id, "User")
    if mid == ctx.id:
        raise RuleError("You cannot remove yourself")
    used = 0
    for sql in ("SELECT COUNT(*) FROM indents WHERE created_by=? OR assigned_to=? OR waiting_on=?",
                "SELECT COUNT(*) FROM pos WHERE created_by=? OR approved_by=? OR waiting_on=?",
                "SELECT COUNT(*) FROM timeline WHERE actor_id=? OR actor_id=? OR actor_id=?",
                "SELECT COUNT(*) FROM members WHERE reports_to=? OR reports_to=? OR reports_to=?",
                "SELECT COUNT(*) FROM grns WHERE received_by=? OR reversed_by=? OR received_by=?",
                "SELECT COUNT(*) FROM local_purchases WHERE recorded_by=? OR waiting_on=? OR decided_by=?",
                "SELECT COUNT(*) FROM indent_bills WHERE recorded_by=? OR recorded_by=? OR recorded_by=?",
                "SELECT COUNT(*) FROM documents WHERE uploaded_by=? OR uploaded_by=? OR uploaded_by=?",
                "SELECT COUNT(*) FROM comments WHERE author_id=? OR author_id=? OR author_id=?",
                "SELECT COUNT(*) FROM events WHERE actor_id IN (?,?,?) AND type NOT LIKE 'admin.%'"):
        used += conn.execute(sql, (mid, mid, mid)).fetchone()[0]
    if used:
        raise RuleError("%s has records or people under them, so they cannot be removed. Deactivate them instead." % m["name"])
    for t in ("sessions", "notifications", "member_sites"):
        conn.execute("DELETE FROM %s WHERE member_id=?" % t, (mid,))
    conn.execute("DELETE FROM members WHERE id=?", (mid,))
    audit(ctx, "user_deleted", "member", mid, name=m["name"], email=m["email"])
    return {"ok": True}


# --------------------------------------------------------------------------- places
def save_office(ctx: Ctx, data: dict, office_id: str | None = None) -> dict:
    _admin(ctx)
    code = numbering.check_code(data.get("code"), "office")
    gst = clean(data.get("gstin")).upper().replace(" ", "") or None
    state = clean(data.get("state")) or None
    if gst:
        if not gstin_ok(gst):
            raise RuleError("%s is not a valid GSTIN" % gst)
        want = STATE_CODES.get((state or "").lower())
        if want and gst[:2] != want:
            raise RuleError("A GSTIN for %s starts with %s; %s is registered in another state" % (state, want, gst))
    pin = re.sub(r"\s", "", clean(data.get("pincode"))) or None
    if pin and not re.match(r"^[1-9][0-9]{5}$", pin):
        raise RuleError("A PIN code has 6 digits")
    email = clean(data.get("email")) or None
    if email:
        from .accounts import email_ok
        email = email_ok(email)
    f = (req(data.get("name"), "Name"), clean(data.get("address")) or None, clean(data.get("city")) or None,
         state, gst, (clean(data.get("phone")) if phone_ok(data.get("phone")) else None))
    if office_id:
        get_or_404(ctx.conn, "offices", office_id, ctx.company_id, "Office")
        ctx.conn.execute("UPDATE offices SET name=?, address=?, city=?, state=?, gstin=?, phone=?, code=?, active=? WHERE id=?", f + (code, 1 if data.get("active", True) else 0, office_id))
    else:
        if db.row(ctx.conn, "SELECT 1 FROM offices WHERE company_id=? AND code=?", (ctx.company_id, code)):
            raise RuleError("An office with code %s already exists" % code)
        office_id = db.new_id()
        ctx.conn.execute("INSERT INTO offices(id, company_id, name, address, city, state, gstin, phone, code) VALUES (?,?,?,?,?,?,?,?,?)", (office_id, ctx.company_id) + f + (code,))
    ctx.conn.execute("UPDATE offices SET pincode=?, email=? WHERE id=?", (pin, email, office_id))
    audit(ctx, "office_saved", "office", office_id, code=code, name=f[0], address=f[1], city=f[2], state=state, gstin=gst, pincode=pin)
    return db.row(ctx.conn, "SELECT * FROM offices WHERE id=?", (office_id,))


def delete_site(ctx: Ctx, site_id: str) -> dict:
    _admin(ctx)
    s = get_or_404(ctx.conn, "sites", site_id, ctx.company_id, "Site")
    for tbl, what in (("indents", "indents"), ("pos", "purchase orders"), ("grns", "receipts"), ("local_purchases", "local purchases")):
        n = ctx.conn.execute("SELECT COUNT(*) FROM %s WHERE site_id=?" % tbl, (site_id,)).fetchone()[0]
        if n:
            raise RuleError("%s has %d %s, so it cannot be deleted. Mark it inactive instead." % (s["name"], n, what))
    ctx.conn.execute("DELETE FROM member_sites WHERE site_id=?", (site_id,))
    ctx.conn.execute("DELETE FROM sites WHERE id=?", (site_id,))
    audit(ctx, "site_deleted", "site", site_id, code=s["code"], name=s["name"])
    return {"ok": True}


def save_site(ctx: Ctx, data: dict, site_id: str | None = None) -> dict:
    _admin(ctx)
    code = numbering.check_code(data.get("code"), "site")
    office_id = req(data.get("office_id"), "Office")
    get_or_404(ctx.conn, "offices", office_id, ctx.company_id, "Office")
    name, loc = req(data.get("name"), "Name"), clean(data.get("location")) or None
    budget = float(num(data.get("budget"), "The budget"))
    if budget < 0:
        raise RuleError("The budget cannot be negative")
    if site_id:
        get_or_404(ctx.conn, "sites", site_id, ctx.company_id, "Site")
        dup = db.row(ctx.conn, "SELECT 1 FROM sites WHERE company_id=? AND code=? AND id<>?", (ctx.company_id, code, site_id))
        if dup:
            raise RuleError("A site with code %s already exists" % code)
        ctx.conn.execute("UPDATE sites SET name=?, location=?, budget=?, office_id=?, code=?, active=? WHERE id=?", (name, loc, budget, office_id, code, 1 if data.get("active", True) else 0, site_id))
    else:
        if db.row(ctx.conn, "SELECT 1 FROM sites WHERE company_id=? AND code=?", (ctx.company_id, code)):
            raise RuleError("A site with code %s already exists" % code)
        site_id = db.new_id()
        ctx.conn.execute("INSERT INTO sites(id, company_id, office_id, code, name, location, budget) VALUES (?,?,?,?,?,?,?)", (site_id, ctx.company_id, office_id, code, name, loc, budget))
    audit(ctx, "site_saved", "site", site_id, code=code, name=name, budget=budget, active=bool(data.get("active", True)))
    return db.row(ctx.conn, "SELECT * FROM sites WHERE id=?", (site_id,))


def save_company(ctx: Ctx, data: dict) -> dict:
    _admin(ctx)
    ctx.conn.execute("UPDATE companies SET name=?, legal_name=?, gstin=?, pan=?, address=?, phone=?, email=? WHERE id=?",
                     (req(data.get("name"), "Name"), clean(data.get("legal_name")) or None, clean(data.get("gstin")) or None, clean(data.get("pan")) or None,
                      clean(data.get("address")) or None, clean(data.get("phone")) or None, clean(data.get("email")) or None, ctx.company_id))
    audit(ctx, "company_saved", "company", ctx.company_id, **{k: clean(data.get(k)) for k in ("name", "gstin", "pan", "address", "phone", "email")})
    return db.row(ctx.conn, "SELECT * FROM companies WHERE id=?", (ctx.company_id,))


# --------------------------------------------------------------------------- roles, settings, vendors
def save_role(ctx: Ctx, key: str, data: dict) -> dict:
    _admin(ctx)
    r = db.row(ctx.conn, "SELECT * FROM roles WHERE company_id=? AND key=?", (ctx.company_id, key))
    from .core import ids_in
    perms = sorted(set(ids_in(data.get("permissions"), "permissions")))
    bad = [p for p in perms if p not in model.ALL_PERMISSIONS]
    if bad:
        raise RuleError("Unknown permission: %s" % bad[0])
    if r and "admin.manage" in json.loads(r["permissions"]) and "admin.manage" not in perms:
        others = [m for m in build_members(ctx.conn, ctx.company_id).values() if m.active and m.can(model.ADMIN) and m.role != key]
        if not others:
            raise RuleError("This is the only role that can administer the system")
    name = req(data.get("name"), "Role name")
    unlimited = 1 if data.get("unlimited") else 0
    limit = _limit(data.get("default_po_limit"), "The default PO limit")
    if r:
        ctx.conn.execute("UPDATE roles SET name=?, permissions=?, default_po_limit=?, unlimited=? WHERE id=?", (name, json.dumps(perms), limit, unlimited, r["id"]))
        old = (json.loads(r["permissions"]), float(r["default_po_limit"] or 0), int(r["unlimited"]))
        if old != (perms, limit, unlimited):
            audit(ctx, "role_saved", "role", key, name=name, permissions=[old[0], perms], default_po_limit=[old[1], limit], unlimited=[old[2], unlimited])
            _tell_top(ctx, "%s changed the role %s (permissions or limits)" % (ctx.me.name, name), "#/admin/roles")
    else:
        k = clean(data.get("key") or ("" if key in ("", "new") else key)).lower().replace(" ", "_")
        if not k:
            raise RuleError("Give the role a key, for example site_supervisor")
        if not re.match(r"^[a-z][a-z0-9_]{1,39}$", k):
            raise RuleError("The role key may contain letters, digits and underscores only, starting with a letter")
        if db.row(ctx.conn, "SELECT 1 FROM roles WHERE company_id=? AND key=?", (ctx.company_id, k)):
            raise RuleError("A role with the key %s already exists" % k)
        ctx.conn.execute("INSERT INTO roles(id, company_id, key, name, permissions, default_po_limit, unlimited) VALUES (?,?,?,?,?,?,?)",
                         (db.new_id(), ctx.company_id, k, name, json.dumps(perms), limit, unlimited))
        key = k
        audit(ctx, "role_created", "role", k, name=name, permissions=perms, default_po_limit=limit, unlimited=unlimited)
    return db.row(ctx.conn, "SELECT * FROM roles WHERE company_id=? AND key=?", (ctx.company_id, key))


def delete_role(ctx: Ctx, key: str) -> dict:
    _admin(ctx)
    r = db.row(ctx.conn, "SELECT * FROM roles WHERE company_id=? AND key=?", (ctx.company_id, key))
    if not r:
        raise NotFound("Role not found")
    n = ctx.conn.execute("SELECT COUNT(*) FROM members WHERE company_id=? AND role_key=?", (ctx.company_id, key)).fetchone()[0]
    if n:
        raise RuleError("%d person(s) have the role %s. Give them another role first." % (n, r["name"]))
    ctx.conn.execute("DELETE FROM roles WHERE id=?", (r["id"],))
    audit(ctx, "role_deleted", "role", key, name=r["name"])
    return {"ok": True}


def save_settings(ctx: Ctx, data: dict) -> dict:
    _admin(ctx)
    for k, v in data.items():
        if k not in SETTING_KEYS:
            continue
        if num(v, SETTING_KEYS[k]) < 0:
            raise RuleError("%s cannot be negative" % SETTING_KEYS[k])
        if k == "default_gst" and num(v) > 28:
            raise RuleError("GST above 28% is not a GST rate")
        ctx.conn.execute("INSERT INTO settings(company_id, key, value) VALUES (?,?,?) ON CONFLICT(company_id, key) DO UPDATE SET value=excluded.value",
                         (ctx.company_id, k, str(num(v))))
    audit(ctx, "settings_saved", "settings", ctx.company_id, **{k: str(v) for k, v in data.items() if k in SETTING_KEYS})
    return {r["key"]: r["value"] for r in db.rows(ctx.conn, "SELECT key, value FROM settings WHERE company_id=?", (ctx.company_id,))}


# The first two digits of a GSTIN are the state's code.
STATE_CODES = {"telangana": "36", "andhra pradesh": "37", "odisha": "21", "karnataka": "29", "tamil nadu": "33", "maharashtra": "27",
               "kerala": "32", "chhattisgarh": "22", "west bengal": "19", "delhi": "07", "gujarat": "24", "madhya pradesh": "23"}

GSTIN = re.compile(r"^[0-3][0-9][A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_GST_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_ok(g: str) -> bool:
    """Format and check digit of an Indian GSTIN."""
    if not GSTIN.match(g):
        return False
    total = 0
    for i, ch in enumerate(g[:14]):
        v = _GST_CHARS.index(ch) * (2 if i % 2 else 1)
        total += v // 36 + v % 36
    return _GST_CHARS[(36 - total % 36) % 36] == g[14]


def phone_ok(p: str) -> str | None:
    """A 10-digit Indian mobile or landline, with or without +91 / 0; kept as digits."""
    p = clean(p)
    if not p:
        return None
    digits = re.sub(r"[\s\-()]", "", p)
    if digits.startswith("+91"):
        digits = digits[3:]
    elif digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]
    if not re.match(r"^[0-9]{10}$", digits):
        raise RuleError("Enter a 10-digit phone number (for example 98480 12345)")
    return digits


def save_vendor(ctx: Ctx, data: dict, vendor_id: str | None = None) -> dict:
    need(ctx, model.VENDOR_MANAGE, "manage vendors")
    email = clean(data.get("email")) or None
    if email:
        from .accounts import email_ok
        email = email_ok(email)
    f = (req(data.get("name"), "Vendor name"), clean(data.get("gstin")).upper().replace(" ", "") or None, clean(data.get("contact")) or None,
         phone_ok(data.get("phone")), email, clean(data.get("address")) or None, clean(data.get("category")) or None)
    gst = f[1]
    if gst and not gstin_ok(gst):
        raise RuleError("%s is not a valid GSTIN. Check it against the vendor's GST certificate." % gst)
    others = "AND id<>?" if vendor_id else ""
    args = (ctx.company_id,) + ((vendor_id,) if vendor_id else ())
    if gst and db.row(ctx.conn, "SELECT 1 FROM vendors WHERE company_id=? %s AND gstin=?" % others, args + (gst,)):
        raise RuleError("Another vendor already has the GSTIN %s" % gst)
    if db.row(ctx.conn, "SELECT 1 FROM vendors WHERE company_id=? %s AND lower(name)=?" % others, args + (f[0].lower(),)):
        raise RuleError("A vendor named %s already exists" % f[0])
    if vendor_id:
        cur = get_or_404(ctx.conn, "vendors", vendor_id, ctx.company_id, "Vendor")
        if cur["active"] and not data.get("active", True):
            open_pos = [r["number"] or "a draft" for r in db.rows(ctx.conn, "SELECT number FROM pos WHERE vendor_id=? AND status IN ('draft','pending_approval','approved','issued','partially_fulfilled')", (vendor_id,))]
            if open_pos and not data.get("confirm"):
                raise RuleError("OPEN_POS: %s has %d open purchase order(s): %s. Deactivate anyway? They cannot be re-issued to this vendor." % (cur["name"], len(open_pos), ", ".join(open_pos[:6])))
        ctx.conn.execute("UPDATE vendors SET name=?, gstin=?, contact=?, phone=?, email=?, address=?, category=?, active=? WHERE id=?", f + (1 if data.get("active", True) else 0, vendor_id))
    else:
        vendor_id = db.new_id()
        ctx.conn.execute("INSERT INTO vendors(id, company_id, name, gstin, contact, phone, email, address, category) VALUES (?,?,?,?,?,?,?,?,?)", (vendor_id, ctx.company_id) + f)
    return db.row(ctx.conn, "SELECT * FROM vendors WHERE id=?", (vendor_id,))


def structure_report(ctx: Ctx) -> list[str]:
    members = build_members(ctx.conn, ctx.company_id)
    out = structure_problems(members)
    active = [m for m in members.values() if m.active]
    tops = [m.name for m in active if not m.reports_to]
    if len(tops) > 1:
        out.append("%s report to no one. Only the person at the top (the MD) should; give the others a manager." % ", ".join(tops))
    for m in active:
        if (m.can(model.INDENT_CREATE) or m.can(model.RECEIPT_RECORD)) and not m.site_ids and not m.can(model.PO_CREATE):
            out.append("%s works at sites but is assigned to none, so they cannot raise indents or receive material" % m.name)
        if m.can(model.INDENT_CREATE) and not m.can(model.INDENT_APPROVE):
            from .domain.hierarchy import chain_above
            try:
                if not any(b.can(model.INDENT_APPROVE) for b in chain_above(m.id, members)):
                    out.append("Nobody above %s can approve indents, so their indents have nowhere to go" % m.name)
            except RuleError:
                pass
        if m.can(model.PO_APPROVE) and m.po_limit is not None and m.po_limit <= 0:
            out.append("%s can approve purchase orders but has a limit of zero" % m.name)
    for table, label in (("indents", "Indent"), ("pos", "Purchase order"), ("local_purchases", "Local purchase")):
        for r in db.rows(ctx.conn, "SELECT number, waiting_on FROM %s WHERE company_id=? AND status='pending_approval'" % table, (ctx.company_id,)):
            w = members.get(r["waiting_on"])
            if not w or not w.active:
                out.append("%s %s is waiting on someone who is no longer active" % (label, r["number"] or "(draft)"))
    return out


def reject_signup(ctx: Ctx, mid: str) -> dict:
    _admin(ctx)
    m = get_or_404(ctx.conn, "members", mid, ctx.company_id, "User")
    if not m["signup_pending"]:
        raise RuleError("This is not a pending account request")
    ctx.conn.execute("DELETE FROM notifications WHERE member_id=?", (mid,))
    ctx.conn.execute("DELETE FROM members WHERE id=?", (mid,))
    return {"ok": True}
