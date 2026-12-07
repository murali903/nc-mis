"""Administration: people and the reporting line, offices, sites, roles, vendors, settings."""
from __future__ import annotations

import json

from . import db
from .core import (Ctx, NotFound, build_members, clean, get_or_404, hash_password, log, need, notify, now, num, req)
from .domain import model, numbering
from .domain.hierarchy import chain_above, check_reporting_change, structure_problems
from .domain.model import RuleError

SETTING_KEYS = {"local_purchase_limit": "Local purchase limit (Rs.)", "default_gst": "Default GST on a PO line (%)"}


def _admin(ctx: Ctx) -> None:
    need(ctx, model.ADMIN, "manage the organisation")


def _validate_email(email: str) -> str:
    e = clean(email).lower()
    if "@" not in e or "." not in e.split("@")[-1]:
        raise RuleError("Enter a valid email address")
    return e


# --------------------------------------------------------------------------- people
def _apply_sites(conn, member_id: str, company_id: str, site_ids) -> None:
    conn.execute("DELETE FROM member_sites WHERE member_id=?", (member_id,))
    for sid in site_ids or []:
        get_or_404(conn, "sites", sid, company_id, "Site")
        conn.execute("INSERT OR IGNORE INTO member_sites(member_id, site_id) VALUES (?,?)", (member_id, sid))


def create_user(ctx: Ctx, data: dict) -> dict:
    _admin(ctx)
    conn = ctx.conn
    name, email = req(data.get("name"), "Name"), _validate_email(data.get("email"))
    password = data.get("password") or ""
    if len(password) < 8:
        raise RuleError("The password must be at least 8 characters")
    if db.row(conn, "SELECT 1 FROM members WHERE lower(email)=?", (email,)):
        raise RuleError("Someone with this email already exists")
    role = db.row(conn, "SELECT * FROM roles WHERE company_id=? AND key=?", (ctx.company_id, data.get("role_key")))
    if not role:
        raise RuleError("Choose a role")
    unlimited = 1 if data.get("po_unlimited") else 0
    limit = float(num(data.get("po_limit", role["default_po_limit"] or 0)))
    mid = db.new_id()
    from .accounts import username_ok
    conn.execute("INSERT INTO members(id, company_id, name, email, phone, password_hash, role_key, po_limit, po_unlimited, username, must_change_password) VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                 (mid, ctx.company_id, name, email, clean(data.get("phone")) or None, hash_password(password), role["key"], limit, unlimited, username_ok(data.get("username"), None, conn)))
    _apply_sites(conn, mid, ctx.company_id, data.get("site_ids"))
    boss = clean(data.get("reports_to")) or None
    if boss:
        check_reporting_change(mid, boss, build_members(conn, ctx.company_id))
        conn.execute("UPDATE members SET reports_to=? WHERE id=?", (boss, mid))
    return get_user(conn, mid)


def get_user(conn, mid: str) -> dict:
    m = db.row(conn, "SELECT id, company_id, name, email, phone, username, signup_pending, role_key, reports_to, po_limit, po_unlimited, active FROM members WHERE id=?", (mid,))
    if not m:
        raise NotFound("User not found")
    m["site_ids"] = [r["site_id"] for r in db.rows(conn, "SELECT site_id FROM member_sites WHERE member_id=?", (mid,))]
    return m


def _pass_work_up(ctx: Ctx, member_id: str) -> int:
    """A deactivated person's pending decisions move to the next person up who may take them."""
    members = build_members(ctx.conn, ctx.company_id)
    moved = 0
    for table, perm, etype in (("indents", model.INDENT_APPROVE, "indent"), ("pos", model.PO_APPROVE, "po"), ("local_purchases", model.INDENT_APPROVE, "lp")):
        for r in db.rows(ctx.conn, "SELECT * FROM %s WHERE waiting_on=?" % table, (member_id,)):
            value = num(r.get("total")) if "total" in r else 0
            target = next((b for b in chain_above(member_id, members) if b.can(perm) and (table != "pos" or b.covers(value))), None)
            if target:
                ctx.conn.execute("UPDATE %s SET waiting_on=? WHERE id=?" % table, (target.id, r["id"]))
                log(ctx.conn, etype, r["id"], ctx.id, "Passed to %s (the previous approver was deactivated)" % target.name)
                notify(ctx.conn, [target.id], "%s was passed to you" % (r.get("number") or "A document"), "#/%s/%s" % ({"indent": "indents", "po": "pos", "lp": "local"}[etype], r["id"]))
                moved += 1
    return moved


def update_user(ctx: Ctx, mid: str, data: dict) -> dict:
    _admin(ctx)
    conn = ctx.conn
    cur = get_or_404(conn, "members", mid, ctx.company_id, "User")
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
        if not db.row(conn, "SELECT 1 FROM roles WHERE company_id=? AND key=?", (ctx.company_id, data["role_key"])):
            raise RuleError("Choose a role")
        fields.append("role_key=?"); args.append(data["role_key"])
    if "po_limit" in data:
        fields.append("po_limit=?"); args.append(float(num(data["po_limit"])))
    if "po_unlimited" in data:
        fields.append("po_unlimited=?"); args.append(1 if data["po_unlimited"] else 0)
    if data.get("password"):
        if len(data["password"]) < 8:
            raise RuleError("The password must be at least 8 characters")
        fields.append("password_hash=?"); args.append(hash_password(data["password"]))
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
    return get_user(conn, mid)


# --------------------------------------------------------------------------- places
def save_office(ctx: Ctx, data: dict, office_id: str | None = None) -> dict:
    _admin(ctx)
    code = numbering.check_code(data.get("code"), "office")
    f = (req(data.get("name"), "Name"), clean(data.get("address")) or None, clean(data.get("city")) or None,
         clean(data.get("state")) or None, clean(data.get("gstin")) or None, clean(data.get("phone")) or None)
    if office_id:
        get_or_404(ctx.conn, "offices", office_id, ctx.company_id, "Office")
        ctx.conn.execute("UPDATE offices SET name=?, address=?, city=?, state=?, gstin=?, phone=?, code=?, active=? WHERE id=?", f + (code, 1 if data.get("active", True) else 0, office_id))
    else:
        if db.row(ctx.conn, "SELECT 1 FROM offices WHERE company_id=? AND code=?", (ctx.company_id, code)):
            raise RuleError("An office with code %s already exists" % code)
        office_id = db.new_id()
        ctx.conn.execute("INSERT INTO offices(id, company_id, name, address, city, state, gstin, phone, code) VALUES (?,?,?,?,?,?,?,?,?)", (office_id, ctx.company_id) + f + (code,))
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
    return {"ok": True}


def save_site(ctx: Ctx, data: dict, site_id: str | None = None) -> dict:
    _admin(ctx)
    code = numbering.check_code(data.get("code"), "site")
    office_id = req(data.get("office_id"), "Office")
    get_or_404(ctx.conn, "offices", office_id, ctx.company_id, "Office")
    name, loc = req(data.get("name"), "Name"), clean(data.get("location")) or None
    budget = float(num(data.get("budget")))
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
    return db.row(ctx.conn, "SELECT * FROM sites WHERE id=?", (site_id,))


def save_company(ctx: Ctx, data: dict) -> dict:
    _admin(ctx)
    ctx.conn.execute("UPDATE companies SET name=?, legal_name=?, gstin=?, pan=?, address=?, phone=?, email=? WHERE id=?",
                     (req(data.get("name"), "Name"), clean(data.get("legal_name")) or None, clean(data.get("gstin")) or None, clean(data.get("pan")) or None,
                      clean(data.get("address")) or None, clean(data.get("phone")) or None, clean(data.get("email")) or None, ctx.company_id))
    return db.row(ctx.conn, "SELECT * FROM companies WHERE id=?", (ctx.company_id,))


# --------------------------------------------------------------------------- roles, settings, vendors
def save_role(ctx: Ctx, key: str, data: dict) -> dict:
    _admin(ctx)
    r = db.row(ctx.conn, "SELECT * FROM roles WHERE company_id=? AND key=?", (ctx.company_id, key))
    perms = sorted(set(data.get("permissions") or []))
    bad = [p for p in perms if p not in model.ALL_PERMISSIONS]
    if bad:
        raise RuleError("Unknown permission: %s" % bad[0])
    if r and "admin.manage" in json.loads(r["permissions"]) and "admin.manage" not in perms:
        others = [m for m in build_members(ctx.conn, ctx.company_id).values() if m.active and m.can(model.ADMIN) and m.role != key]
        if not others:
            raise RuleError("This is the only role that can administer the system")
    name = req(data.get("name"), "Role name")
    unlimited = 1 if data.get("unlimited") else 0
    limit = float(num(data.get("default_po_limit")))
    if r:
        ctx.conn.execute("UPDATE roles SET name=?, permissions=?, default_po_limit=?, unlimited=? WHERE id=?", (name, json.dumps(perms), limit, unlimited, r["id"]))
    else:
        k = key.strip().lower().replace(" ", "_")
        if not k.replace("_", "").isalnum():
            raise RuleError("The role key may contain letters, digits and underscores only")
        ctx.conn.execute("INSERT INTO roles(id, company_id, key, name, permissions, default_po_limit, unlimited) VALUES (?,?,?,?,?,?,?)",
                         (db.new_id(), ctx.company_id, k, name, json.dumps(perms), limit, unlimited))
        key = k
    return db.row(ctx.conn, "SELECT * FROM roles WHERE company_id=? AND key=?", (ctx.company_id, key))


def save_settings(ctx: Ctx, data: dict) -> dict:
    _admin(ctx)
    for k, v in data.items():
        if k not in SETTING_KEYS:
            continue
        if num(v) < 0:
            raise RuleError("%s cannot be negative" % SETTING_KEYS[k])
        ctx.conn.execute("INSERT INTO settings(company_id, key, value) VALUES (?,?,?) ON CONFLICT(company_id, key) DO UPDATE SET value=excluded.value",
                         (ctx.company_id, k, str(num(v))))
    return {r["key"]: r["value"] for r in db.rows(ctx.conn, "SELECT key, value FROM settings WHERE company_id=?", (ctx.company_id,))}


def save_vendor(ctx: Ctx, data: dict, vendor_id: str | None = None) -> dict:
    need(ctx, model.VENDOR_MANAGE, "manage vendors")
    f = (req(data.get("name"), "Vendor name"), clean(data.get("gstin")).upper() or None, clean(data.get("contact")) or None,
         clean(data.get("phone")) or None, clean(data.get("email")) or None, clean(data.get("address")) or None, clean(data.get("category")) or None)
    gst = f[1]
    if gst and len(gst) != 15:
        raise RuleError("A GSTIN has 15 characters")
    if vendor_id:
        get_or_404(ctx.conn, "vendors", vendor_id, ctx.company_id, "Vendor")
        ctx.conn.execute("UPDATE vendors SET name=?, gstin=?, contact=?, phone=?, email=?, address=?, category=?, active=? WHERE id=?", f + (1 if data.get("active", True) else 0, vendor_id))
    else:
        vendor_id = db.new_id()
        ctx.conn.execute("INSERT INTO vendors(id, company_id, name, gstin, contact, phone, email, address, category) VALUES (?,?,?,?,?,?,?,?,?)", (vendor_id, ctx.company_id) + f)
    return db.row(ctx.conn, "SELECT * FROM vendors WHERE id=?", (vendor_id,))


def structure_report(ctx: Ctx) -> list[str]:
    return structure_problems(build_members(ctx.conn, ctx.company_id))


def reject_signup(ctx: Ctx, mid: str) -> dict:
    _admin(ctx)
    m = get_or_404(ctx.conn, "members", mid, ctx.company_id, "User")
    if not m["signup_pending"]:
        raise RuleError("This is not a pending account request")
    ctx.conn.execute("DELETE FROM notifications WHERE member_id=?", (mid,))
    ctx.conn.execute("DELETE FROM members WHERE id=?", (mid,))
    return {"ok": True}
