"""Work orders: a labour order to one vendor under one work head of one project.

Use-cases only; the rules they apply are in rules/wo_state.py (statuses, items, amounts) and
rules/routing.py (who approves). One version of the terms is kept per revision; Phase 1 writes
revision 0 only (design document, decision T4).

Who does what:
  * QS or PM drafts and edits a draft.            * PM submits.
  * Whoever it then waits on approves or returns. * Anyone above them may take it over.
  * PM assigns the Site Engineers who enter daily labour for it.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from .. import pdfdocs, core, db
from ..core import Ctx, Forbidden, NotFound
from ..domain.model import RuleError
from . import access as acc
from . import inputs, masters, team
from .rules import routing, scope
from .rules import wo_state as ws

ENTITY = "lb_wo"
MAX_ITEMS = 100


MAX_VALUE = Decimal("9999999999.99")          # Rs. 999 crore: beyond this the amount in words cannot be printed


# ------------------------------------------------------------------ loading
def _wo(ctx: Ctx, wo_id) -> dict:
    wo = db.row(ctx.conn, "SELECT * FROM lb_work_orders WHERE id=? AND company_id=?", (wo_id if isinstance(wo_id, str) else "", ctx.company_id))
    if not wo:
        raise NotFound("Work order not found")
    return wo


def _revision(ctx: Ctx, wo: dict) -> dict:
    """The version in force: the approved one of an issued work order, or the only one of a draft.
    A revision being prepared or waiting for approval (wo_revisions.py) is never returned here."""
    if wo.get("current_revision_id"):
        return db.row(ctx.conn, "SELECT * FROM lb_wo_revisions WHERE id=?", (wo["current_revision_id"],))
    return db.row(ctx.conn, "SELECT * FROM lb_wo_revisions WHERE wo_id=? ORDER BY revision_no DESC LIMIT 1", (wo["id"],))


def _items(ctx: Ctx, revision_id: str) -> list[dict]:
    return db.rows(ctx.conn, """SELECT i.*, s.name sub_head_name, c.name category_name
                                FROM lb_wo_items i LEFT JOIN lb_sub_heads s ON s.id=i.sub_head_id
                                LEFT JOIN lb_labour_categories c ON c.id=i.labour_category_id
                                WHERE i.revision_id=? ORDER BY i.line_no""", (revision_id,))


def _engineers(ctx: Ctx, wo_id: str) -> list[str]:
    return [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_wo_engineers WHERE wo_id=? AND removed_at IS NULL ORDER BY assigned_at", (wo_id,))]


def limits(ctx: Ctx) -> routing.Limits:
    out: routing.Limits = {}
    for r in db.rows(ctx.conn, "SELECT member_id, wo_limit, wo_unlimited FROM lb_member_limits WHERE company_id=?", (ctx.company_id,)):
        out[r["member_id"]] = Decimal("Infinity") if r["wo_unlimited"] else (Decimal(str(r["wo_limit"])) if r["wo_limit"] is not None else None)
    return out


def has_records(ctx: Ctx, wo_id: str) -> bool:
    """True once labour has been recorded against the work order. (Attendance arrives with migration 0004.)"""
    for table in ("lb_attendance_entries", "lb_advances", "lb_bills"):          # requirements: cancel only if no attendance, advance or bill exists
        if _table_exists(ctx.conn, table) and db.row(ctx.conn, "SELECT 1 FROM %s WHERE wo_id=? LIMIT 1" % table, (wo_id,)) is not None:
            return True
    return False


def _table_exists(conn, table: str) -> bool:
    if db.USE_PG:
        return bool(conn.execute("SELECT to_regclass(?) IS NOT NULL", (table,)).fetchone()[0])
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


# ------------------------------------------------------------------ who may see and do what
def _may_view(ctx: Ctx, a: scope.Access, wo: dict) -> bool:
    if wo["waiting_on"] == ctx.id or (ctx.id in core.json_list(wo["involved"]) and _is_above_the_raiser(ctx, wo)):
        return True                                       # an approver up the line need not be on the project
    if db.row(ctx.conn, "SELECT 1 FROM lb_wo_revisions WHERE wo_id=? AND status='pending_approval' AND waiting_on=?", (wo["id"], ctx.id)):
        return True                                       # so can the person a revision of it is waiting on
    if not a.sees_project(wo["site_id"]):
        return False
    if a.roles_on(wo["site_id"]) == frozenset({scope.SITE_ENGINEER}):
        return wo["status"] == ws.ACTIVE and ctx.id in _engineers(ctx, wo["id"])
    return a.can(scope.WO_VIEW, wo["site_id"])


def _is_above_the_raiser(ctx: Ctx, wo: dict) -> bool:
    """True for someone up the reporting line of whoever submitted the work order: the people who decide it.
    Having once worked on a work order does not keep it open to someone later taken off the project."""
    from ..domain.hierarchy import chain_above
    try:
        return ctx.id in [x.id for x in chain_above(wo["submitted_by"] or wo["created_by"], ctx.members)]
    except RuleError:
        return False


def _open_for_decisions(ctx: Ctx, wo: dict, approving: bool = False) -> None:
    """A closed project is read-only; a project on hold takes no new work orders, so none is approved on it either."""
    status = team.project_status(db.row(ctx.conn, "SELECT * FROM sites WHERE id=?", (wo["site_id"],)))
    if status == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    if approving and status != "active":
        raise RuleError("This project is on hold, so no work order can be approved on it")


def _actions(ctx: Ctx, a: scope.Access, wo: dict, value: Decimal, lim: routing.Limits) -> list[str]:
    site, out = wo["site_id"], []
    if wo["status"] == ws.DRAFT and a.can(scope.WO_DRAFT, site):
        out.append("edit")
        if not wo["number"] and wo["created_by"] == ctx.id:
            out.append("delete")
    if wo["status"] == ws.DRAFT and a.can(scope.WO_SUBMIT, site):
        out.append("submit")
    if wo["status"] == ws.PENDING:
        if wo["waiting_on"] == ctx.id:
            out += ["approve", "return"]
        else:
            try:
                routing.can_take_over(ctx.id, wo["waiting_on"], value, ctx.members, lim)
                out.append("take_over")
            except RuleError:
                pass
    if ws.can_assign_engineers(wo["status"]) and a.can(scope.WO_ASSIGN, site):
        out.append("assign_engineers")
    if wo["status"] == ws.ACTIVE and a.can(scope.WO_SUBMIT, site):
        out.append("weekly_billing")                              # switch weekly billing from the daily labour reports on or off
    if a.can(scope.WO_SUBMIT, site) and wo["status"] in (ws.PENDING, ws.ACTIVE) or (wo["status"] == ws.DRAFT and wo["number"] and a.can(scope.WO_SUBMIT, site)):
        out.append("cancel")
    return out


def _name(ctx: Ctx, member_id) -> str | None:
    m = ctx.members.get(member_id) if member_id else None
    return m.name if m else None


# ------------------------------------------------------------------ reading
def _summary(ctx: Ctx, wo: dict, rev: dict, sites: dict, heads: dict, vendors: dict) -> dict:
    expiry = dt.date.fromisoformat(rev["expiry_date"]) if rev["expiry_date"] else None
    shown = ws.shown_status(wo["status"], expiry, core.today())
    v = vendors[wo["vendor_id"]]
    return {"id": wo["id"], "number": wo["number"], "status": wo["status"], "shown_status": shown, "status_name": ws.STATUS_NAMES[shown],
            "site_id": wo["site_id"], "project_code": sites[wo["site_id"]]["code"], "project_name": sites[wo["site_id"]]["name"],
            "work_head_id": wo["work_head_id"], "work_head": heads[wo["work_head_id"]], "vendor_id": v["id"], "vendor": v["name"], "vendor_code": v["code"],
            "wo_date": wo["wo_date"], "start_date": wo["start_date"], "expiry_date": rev["expiry_date"],
            "days_to_expiry": ws.days_to_expiry(expiry, core.today()) if wo["status"] == ws.ACTIVE else None,
            "weekly_billing": bool(wo.get("weekly_billing")),
            "value": float(rev["value"]), "waiting_on": wo["waiting_on"], "waiting_on_name": _name(ctx, wo["waiting_on"]),
            "created_by_name": _name(ctx, wo["created_by"]), "updated_at": wo["updated_at"]}


def _lookups(ctx: Ctx) -> tuple[dict, dict, dict]:
    sites = {s["id"]: s for s in db.rows(ctx.conn, "SELECT id, code, name FROM sites WHERE company_id=?", (ctx.company_id,))}
    heads = {r["id"]: r["name"] for r in db.rows(ctx.conn, "SELECT w.id, n.name FROM lb_work_heads w JOIN lb_work_head_names n ON n.id=w.name_id WHERE w.company_id=?", (ctx.company_id,))}
    vendors = {v["id"]: v for v in db.rows(ctx.conn, "SELECT id, code, name, status FROM lb_vendors WHERE company_id=?", (ctx.company_id,))}
    return sites, heads, vendors


def list_work_orders(ctx: Ctx) -> dict:
    a = acc.load(ctx)
    sites, heads, vendors = _lookups(ctx)
    revs = {}
    for r in db.rows(ctx.conn, """SELECT r.*, w.current_revision_id cur FROM lb_wo_revisions r JOIN lb_work_orders w ON w.id=r.wo_id
                                  WHERE w.company_id=? ORDER BY r.revision_no""", (ctx.company_id,)):
        if r["cur"] is None or r["cur"] == r["id"]:           # the version in force, not a revision still being prepared
            revs[r["wo_id"]] = r
    out = []
    for wo in db.rows(ctx.conn, "SELECT * FROM lb_work_orders WHERE company_id=? ORDER BY created_at DESC", (ctx.company_id,)):
        if _may_view(ctx, a, wo):
            row = _summary(ctx, wo, revs[wo["id"]], sites, heads, vendors)
            out.append(acc.shaped(a, row, wo["site_id"]) if a.any else row)
    can_draft = [{"id": sid, "code": sites[sid]["code"], "name": sites[sid]["name"]} for sid in sites if a.can(scope.WO_DRAFT, sid)]
    return {"work_orders": out, "draft_projects": sorted(can_draft, key=lambda p: p["code"]),
            "statuses": [[k, v] for k, v in ws.STATUS_NAMES.items()]}


def waiting_count(ctx: Ctx) -> int:
    """How many work orders are waiting on this person."""
    return db.row(ctx.conn, "SELECT COUNT(*) n FROM lb_work_orders WHERE company_id=? AND waiting_on=? AND status=?", (ctx.company_id, ctx.id, ws.PENDING))["n"]


def get_work_order(ctx: Ctx, wo_id: str) -> dict:
    a = acc.load(ctx)
    wo = _wo(ctx, wo_id)
    if not _may_view(ctx, a, wo):
        raise NotFound("Work order not found")
    return _detail(ctx, a, wo)


def _gst(ctx: Ctx, wo: dict) -> dict | None:
    v = db.row(ctx.conn, "SELECT gst_registered, gstin, gst_rate FROM lb_vendors WHERE id=?", (wo["vendor_id"],))
    if not v or not v["gst_registered"]:
        return None
    office = pdfdocs._site_office(ctx.conn, wo["site_id"])
    co = pdfdocs._company(ctx)
    return {"company_gstin": (office or {}).get("gstin") or co.get("gstin"), "vendor_gstin": v["gstin"], "rate": float(v["gst_rate"] or 0)}


def approver(ctx: Ctx, wo: dict, value: Decimal) -> dict | None:
    """Who approved the order, or who will: {name, designation, pending}. None when it cannot be worked out."""
    pending = wo["status"] not in (ws.ACTIVE, ws.CLOSED)
    if not pending:
        who = wo["decided_by"]
    elif wo["status"] == ws.PENDING:
        who = wo["waiting_on"]
    elif wo["status"] == ws.DRAFT and wo["in_charge_id"] in ctx.members and value > 0:
        try:
            r = routing.route(wo["in_charge_id"], value, ctx.members, limits(ctx))
            who = r.approver.id if r.approver else wo["in_charge_id"]      # no approver: within the PM's own limit
        except RuleError:
            return None
    else:
        return None
    m = db.row(ctx.conn, "SELECT m.name, r.name role FROM members m LEFT JOIN roles r ON r.company_id=m.company_id AND r.key=m.role_key WHERE m.id=?", (who,)) if who else None
    return {"name": m["name"], "designation": m["role"] or "", "pending": pending} if m else None


def _detail(ctx: Ctx, a: scope.Access, wo: dict) -> dict:
    rev = _revision(ctx, wo)
    sites, heads, vendors = _lookups(ctx)
    out = _summary(ctx, wo, rev, sites, heads, vendors)
    items = _items(ctx, rev["id"])
    value = Decimal(str(rev["value"]))
    engineers = _engineers(ctx, wo["id"])
    out.update({
        "revision_no": rev["revision_no"], "validity_months": rev["validity_months"], "expected_strength": rev["expected_strength"],
        "weekly_advance_per_person": float(rev["weekly_advance_per_person"]) if rev["weekly_advance_per_person"] is not None else None,
        "sd_pct": float(rev["sd_pct"]) if rev["sd_pct"] is not None else None, "terms": rev["terms"],
        "vendor_status": vendors[wo["vendor_id"]]["status"],
        "approver": approver(ctx, wo, value),
        # submitting a draft someone else raised is this person's approval of it, and the screen says so
        "submit_is_approval": wo["status"] == ws.DRAFT and wo["created_by"] != ctx.id,
        "gst": _gst(ctx, wo),
        "in_charge_id": wo["in_charge_id"], "in_charge_name": _name(ctx, wo["in_charge_id"]),
        "submitted_by_name": _name(ctx, wo["submitted_by"]), "submitted_at": wo["submitted_at"],
        "decided_by_name": _name(ctx, wo["decided_by"]), "decided_at": wo["decided_at"], "last_remarks": wo["last_remarks"],
        "items": [{"id": i["id"], "line_no": i["line_no"], "basis": i["basis"], "basis_name": ws.BASIS_NAMES[i["basis"]],
                   "sub_head_id": i["sub_head_id"], "labour_category_id": i["labour_category_id"],
                   "name": i["sub_head_name"] if i["basis"] == ws.PRW else i["category_name"], "unit": i["unit"],
                   "hours_per_day": i["hours_per_day"],
                   "quantity": float(i["quantity"]), "rate": float(i["rate"]), "amount": float(ws.amount(i["quantity"], i["rate"]))} for i in items],
        "engineers": [{"member_id": m, "name": _name(ctx, m)} for m in engineers],
        "history": _history(ctx, wo["id"]),
        "warnings": _warnings(ctx, wo, items),
        "actions": _actions(ctx, a, wo, value, limits(ctx)),
    })
    from . import wo_revisions                     # imported here: it builds on this module
    out["revisions"] = wo_revisions.history(ctx, wo)
    out["pending_revision"] = wo_revisions.pending_view(ctx, a, wo)
    if wo_revisions.may_start(ctx, a, wo):
        out["actions"].append("revise")
    if wo["status"] == ws.ACTIVE and _table_exists(ctx.conn, "lb_attendance_entries"):
        from . import attendance                   # imported here: attendance is a later layer
        out["provisional_entries"] = attendance.provisional_count(ctx, wo)
        if out["provisional_entries"] and a.can(scope.WO_SUBMIT, wo["site_id"]):
            out["actions"].append("attach_provisional")
    if a.any and not a.sees_money(wo["site_id"]):
        # free text may quote a value or a rate, so a Site Engineer gets the steps without the words
        out["history"] = [dict(hh, remarks=None) for hh in out["history"]]
        out["terms"] = out["last_remarks"] = None
        out["warnings"] = []
        out["pending_revision"] = None
        out["revisions"] = [dict(r, reason=None) for r in out["revisions"]]
    return acc.shaped(a, out, wo["site_id"]) if a.any else out


def _history(ctx: Ctx, wo_id: str) -> list[dict]:
    rows = db.rows(ctx.conn, "SELECT at, actor_id, action, remarks FROM timeline WHERE entity_type=? AND entity_id=? ORDER BY id", (ENTITY, wo_id))
    return [{"at": r["at"], "actor": _name(ctx, r["actor_id"]) or "System", "action": r["action"], "remarks": r["remarks"]} for r in rows]


def _warnings(ctx: Ctx, wo: dict, items: list[dict]) -> list[str]:
    """Things the approver should know that do not stop the work order."""
    out = []
    if wo["status"] in (ws.CLOSED, ws.CANCELLED):
        return out
    for i in items:
        if i["basis"] != ws.PRW:
            continue
        sub = db.row(ctx.conn, "SELECT name, unit, boq_quantity FROM lb_sub_heads WHERE id=?", (i["sub_head_id"],))
        others = db.row(ctx.conn, """SELECT COALESCE(SUM(i.quantity), 0) q FROM lb_wo_items i
                                     JOIN lb_wo_revisions r ON r.id=i.revision_id JOIN lb_work_orders w ON w.id=r.wo_id
                                     WHERE i.sub_head_id=? AND w.id<>? AND w.status IN ('pending_approval', 'active')
                                       AND (r.id=w.current_revision_id OR (w.current_revision_id IS NULL
                                            AND r.revision_no=(SELECT MAX(revision_no) FROM lb_wo_revisions x WHERE x.wo_id=w.id)))""", (i["sub_head_id"], wo["id"]))["q"]
        ordered = Decimal(str(others)) + Decimal(str(i["quantity"]))
        boq = Decimal(str(sub["boq_quantity"]))
        if ordered > boq:
            out.append("%s: %s %s ordered across work orders, against a BOQ quantity of %s" % (sub["name"], _q(ordered), sub["unit"], _q(boq)))
    same = db.rows(ctx.conn, """SELECT w.number, r.value FROM lb_work_orders w JOIN lb_wo_revisions r ON r.id=w.current_revision_id
                                WHERE w.site_id=? AND w.vendor_id=? AND w.work_head_id=? AND w.id<>? AND w.status='active'""", (wo["site_id"], wo["vendor_id"], wo["work_head_id"], wo["id"]))
    if same:
        out.append("This vendor already has %s under this work head: %s, Rs. %s in all with this one" % (
            "an active work order" if len(same) == 1 else "%d active work orders" % len(same), ", ".join(x["number"] for x in same),
            core.inr(sum(Decimal(str(x["value"])) for x in same) + ws.total(items))))
    v = db.row(ctx.conn, "SELECT status FROM lb_vendors WHERE id=?", (wo["vendor_id"],))
    if v["status"] == "blocked":
        out.append("This vendor has been blocked by Accounts")
    if v["status"] == "incomplete":
        out.append("This vendor's tax and Tally details are not complete yet")
    return out


def _q(d: Decimal) -> str:
    s = format(d.normalize(), "f")
    return s


# ------------------------------------------------------------------ drafting
def _header(ctx: Ctx, data: dict, cur: dict | None, cur_rev: dict | None) -> tuple[dict, dict]:
    """The work order's own fields and its terms, cleaned. Missing ones stay empty until submission."""
    get = lambda k, row: data[k] if k in data else (row[k] if row else None)
    site_id = cur["site_id"] if cur else inputs.ident(data.get("site_id"), "a project")
    if cur and "site_id" in data and data["site_id"] != cur["site_id"]:
        raise RuleError("The project of a work order cannot be changed")
    wh_id = inputs.ident(get("work_head_id", cur), "a work head")
    wh = db.row(ctx.conn, "SELECT * FROM lb_work_heads WHERE id=? AND company_id=?", (wh_id, ctx.company_id))
    if not wh or wh["site_id"] != site_id:
        raise RuleError("Choose a work head of this project")
    if wh["status"] != "active" and (not cur or cur["work_head_id"] != wh_id):
        raise RuleError("This work head is closed: no new work order can be raised on it")
    vendor_id = inputs.ident(get("vendor_id", cur), "a vendor")
    vendor = db.row(ctx.conn, "SELECT * FROM lb_vendors WHERE id=? AND company_id=?", (vendor_id, ctx.company_id))
    if not vendor:
        raise RuleError("Choose a vendor")
    if vendor["status"] == "blocked":
        raise RuleError("%s is blocked and cannot be given a work order" % vendor["name"])
    in_charge = get("in_charge_id", cur)
    if in_charge in (None, ""):
        in_charge = None
    elif not isinstance(in_charge, str) or in_charge not in ctx.members or not ctx.members[in_charge].active:
        raise RuleError("Choose the project manager in charge")
    elif acc.for_member(ctx, in_charge).project_roles.get(site_id) != scope.PM:
        raise RuleError("The person in charge must be a project manager of this project")
    months = get("validity_months", cur_rev)
    strength = get("expected_strength", cur_rev)
    advance = get("weekly_advance_per_person", cur_rev)
    wo = {"site_id": site_id, "work_head_id": wh_id, "vendor_id": vendor_id, "in_charge_id": in_charge,
          "wo_date": inputs.date(get("wo_date", cur), "Work order date"), "start_date": inputs.date(get("start_date", cur), "Start date")}
    rev = {"validity_months": None if months in (None, "") else inputs.whole(months, "Validity (months)", 1, 120),
           "expected_strength": None if strength in (None, "") else inputs.whole(strength, "Expected strength", 0, 100000),
           "weekly_advance_per_person": None if advance in (None, "") else inputs.money(advance, "Weekly advance per person"),
           "sd_pct": inputs.percent(get("sd_pct", cur_rev), "Security deposit (%)"),
           "terms": inputs.text(get("terms", cur_rev), "Terms and scope notes", 5000)}
    return wo, rev


def _clean_items(ctx: Ctx, raw, work_head_id: str) -> list[dict]:
    rows = core.rows_in(raw, "items", MAX_ITEMS)
    subs = {s["id"]: s for s in db.rows(ctx.conn, "SELECT id, unit, active FROM lb_sub_heads WHERE work_head_id=?", (work_head_id,))}
    cats = {c["id"]: c for c in db.rows(ctx.conn, "SELECT id, active FROM lb_labour_categories WHERE company_id=?", (ctx.company_id,))}
    out = []
    for n, r in enumerate(rows, 1):
        try:
            basis = inputs.choice(r.get("basis"), ws.BASIS_NAMES, "kind of item")
            item = {"basis": basis, "sub_head_id": None, "labour_category_id": None,
                    "quantity": inputs.quantity(r.get("quantity") if r.get("quantity") not in (None, "") else 0, "Quantity"),
                    "rate": inputs.money(r.get("rate") if r.get("rate") not in (None, "") else 0, "Rate")}
            if basis == ws.PRW:
                sid = inputs.ident(r.get("sub_head_id"), "a sub-head")
                if sid not in subs:
                    raise RuleError("Choose a sub-head of this work head")
                item.update(sub_head_id=sid, unit=subs[sid]["unit"])
            else:
                cid = inputs.ident(r.get("labour_category_id"), "a labour category")
                if cid not in cats:
                    raise RuleError("Choose a labour category")
                item.update(labour_category_id=cid, unit=ws.UNIT_FOR[basis])
                if basis == ws.NMR:
                    hours = r.get("hours_per_day")
                    hours = int(hours) if isinstance(hours, str) and hours.strip().isdigit() and hours.isascii() else hours
                    if hours not in ws.SHIFT_HOURS or isinstance(hours, bool):
                        raise RuleError("Choose the hours in one man-day: 8 or 12")
                    item["hours_per_day"] = hours
        except RuleError as e:
            raise RuleError("Item %d: %s" % (n, e))
        out.append(item)
    return out


def _write_items(ctx: Ctx, revision_id: str, items: list[dict]) -> Decimal:
    ctx.conn.execute("DELETE FROM lb_wo_items WHERE revision_id=?", (revision_id,))
    for n, i in enumerate(items, 1):
        ctx.conn.execute("INSERT INTO lb_wo_items(id, revision_id, line_no, basis, sub_head_id, labour_category_id, unit, quantity, rate, hours_per_day) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (db.new_id(), revision_id, n, i["basis"], i["sub_head_id"], i["labour_category_id"], i["unit"], inputs.db_num(i["quantity"]), inputs.db_num(i["rate"]), i.get("hours_per_day")))
    value = ws.total(items)
    if value > MAX_VALUE:
        raise RuleError("The work order value is too large. Check the quantities and rates.")
    return value


def _draft_guard(ctx: Ctx, site_id: str) -> scope.Access:
    a = acc.load(ctx)
    acc.need(a, scope.WO_DRAFT, site_id, "draft work orders")
    site = db.row(ctx.conn, "SELECT * FROM sites WHERE id=? AND company_id=?", (site_id, ctx.company_id))
    if team.project_status(site) != "active":
        raise RuleError("This project is %s, so no work order can be raised or changed on it" % team.STATUS_NAMES[team.project_status(site)].lower())
    return a


def create_draft(ctx: Ctx, data: dict) -> dict:
    site_id = inputs.ident(data.get("site_id"), "a project")
    a = _draft_guard(ctx, site_id)
    wo, rev = _header(ctx, data, None, None)
    if rev["sd_pct"] is None and "sd_pct" not in data:
        rev["sd_pct"] = inputs.percent(masters.setting(ctx, ctx.company_id, "default_sd_pct"), "Security deposit (%)")
    if wo["in_charge_id"] is None and a.project_roles.get(site_id) == scope.PM:
        wo["in_charge_id"] = ctx.id
    items = _clean_items(ctx, data.get("items"), wo["work_head_id"])
    wid, rid, now = db.new_id(), db.new_id(), core.now()
    ctx.conn.execute("""INSERT INTO lb_work_orders(id, company_id, site_id, work_head_id, vendor_id, wo_date, start_date, in_charge_id, status, involved, created_by, created_at, updated_at)
                        VALUES (?,?,?,?,?,?,?,?,'draft',?,?,?,?)""",
                     (wid, ctx.company_id, wo["site_id"], wo["work_head_id"], wo["vendor_id"], wo["wo_date"], wo["start_date"], wo["in_charge_id"], '["%s"]' % ctx.id, ctx.id, now, now))
    ctx.conn.execute("INSERT INTO lb_wo_revisions(id, wo_id, revision_no, status, created_at) VALUES (?,?,0,'draft',?)", (rid, wid, now))
    _save_revision(ctx, rid, wo, rev, items)
    if inputs.flag(data.get("weekly_billing")):
        ctx.conn.execute("UPDATE lb_work_orders SET weekly_billing=1 WHERE id=?", (wid,))
    core.log(ctx.conn, ENTITY, wid, ctx.id, "Draft created")
    core.emit(ctx, "labour.wo.drafted", ENTITY, wid, ctx.id, ctx.company_id, site_id=site_id)
    return _detail(ctx, a, _wo(ctx, wid))


def _save_revision(ctx: Ctx, rid: str, wo: dict, rev: dict, items: list[dict]) -> Decimal:
    value = _write_items(ctx, rid, items)
    expiry = None
    if wo["start_date"] and rev["validity_months"]:
        expiry = ws.expiry_date(dt.date.fromisoformat(wo["start_date"]), rev["validity_months"]).isoformat()
    ctx.conn.execute("UPDATE lb_wo_revisions SET validity_months=?, expiry_date=?, expected_strength=?, weekly_advance_per_person=?, sd_pct=?, terms=?, value=? WHERE id=?",
                     (rev["validity_months"], expiry, rev["expected_strength"], inputs.db_num(rev["weekly_advance_per_person"]), inputs.db_num(rev["sd_pct"]), rev["terms"], inputs.db_num(value), rid))
    return value


def update_draft(ctx: Ctx, wo_id: str, data: dict) -> dict:
    """Changes a draft. Anyone who may draft on the project may edit it (a QS drafts, the PM completes)."""
    cur = _wo(ctx, wo_id)
    a = _draft_guard(ctx, cur["site_id"])
    if not ws.can_edit(cur["status"]):
        raise RuleError("This work order can no longer be edited (it is %s)" % ws.STATUS_NAMES[cur["status"]].lower())
    cur_rev = _revision(ctx, cur)
    wo, rev = _header(ctx, data, cur, cur_rev)
    if cur["number"] and (wo["vendor_id"] != cur["vendor_id"] or wo["work_head_id"] != cur["work_head_id"]):
        raise RuleError("The vendor and work head cannot change once a work order has its number. Cancel it and raise a new one.")
    if "items" in data:
        items = _clean_items(ctx, data.get("items"), wo["work_head_id"])
    else:
        items = [dict(i) for i in _items(ctx, cur_rev["id"])]
        if wo["work_head_id"] != cur["work_head_id"]:
            items = [i for i in items if i["basis"] != ws.PRW]            # sub-heads belong to the old work head
    ctx.conn.execute("UPDATE lb_work_orders SET work_head_id=?, vendor_id=?, wo_date=?, start_date=?, in_charge_id=?, updated_at=? WHERE id=?",
                     (wo["work_head_id"], wo["vendor_id"], wo["wo_date"], wo["start_date"], wo["in_charge_id"], core.now(), cur["id"]))
    new_value = _save_revision(ctx, cur_rev["id"], wo, rev, items)
    if "weekly_billing" in data:
        ctx.conn.execute("UPDATE lb_work_orders SET weekly_billing=? WHERE id=?", (1 if inputs.flag(data["weekly_billing"]) else 0, cur["id"]))
    core.add_involved(ctx.conn, "lb_work_orders", cur["id"], ctx.id)
    old_value = Decimal(str(cur_rev["value"]))
    changed = "Value Rs. %s, was Rs. %s" % (core.inr(new_value), core.inr(old_value)) if new_value != old_value else None
    core.log(ctx.conn, ENTITY, cur["id"], ctx.id, "Draft saved", changed)
    core.emit(ctx, "labour.wo.draft_changed", ENTITY, cur["id"], ctx.id, ctx.company_id, number=cur["number"], old={"value": float(old_value), "vendor_id": cur["vendor_id"], "start_date": cur["start_date"]},
              new={"value": float(new_value), "vendor_id": wo["vendor_id"], "start_date": wo["start_date"]})
    return _detail(ctx, a, _wo(ctx, cur["id"]))


def delete_draft(ctx: Ctx, wo_id: str) -> dict:
    """Removes a draft that was never submitted. Only its creator may."""
    wo = _wo(ctx, wo_id)
    acc.need(acc.load(ctx), scope.WO_DRAFT, wo["site_id"], "delete work order drafts")
    if wo["status"] != ws.DRAFT or wo["number"]:
        raise RuleError("Only a draft that was never submitted can be deleted")
    if wo["created_by"] != ctx.id:
        raise Forbidden("Only the person who created a draft can delete it")
    rev = _revision(ctx, wo)
    ctx.conn.execute("DELETE FROM lb_wo_items WHERE revision_id=?", (rev["id"],))
    ctx.conn.execute("DELETE FROM lb_wo_engineers WHERE wo_id=?", (wo["id"],))
    ctx.conn.execute("DELETE FROM lb_wo_revisions WHERE wo_id=?", (wo["id"],))
    ctx.conn.execute("DELETE FROM lb_work_orders WHERE id=?", (wo["id"],))
    ctx.conn.execute("DELETE FROM timeline WHERE entity_type=? AND entity_id=?", (ENTITY, wo["id"]))
    core.emit(ctx, "labour.wo.draft_deleted", ENTITY, wo["id"], ctx.id, ctx.company_id, site_id=wo["site_id"])
    return {"ok": True}


# ------------------------------------------------------------------ submitting and deciding
def _next_number(ctx: Ctx, site_id: str) -> str:
    code = db.row(ctx.conn, "SELECT code FROM sites WHERE id=?", (site_id,))["code"]
    key = "lb:wo:" + site_id
    ctx.conn.execute("INSERT INTO counters(key, value) VALUES (?,0) ON CONFLICT(key) DO NOTHING", (key,))
    ctx.conn.execute("UPDATE counters SET value=value+1 WHERE key=?", (key,))
    return "%s/WO/%03d" % (code, ctx.conn.execute("SELECT value FROM counters WHERE key=?", (key,)).fetchone()[0])


def _complete(ctx: Ctx, wo: dict, rev: dict, items: list[dict]) -> None:
    """Everything a work order needs before it leaves draft."""
    for value, label in ((wo["wo_date"], "Work order date"), (wo["start_date"], "Start date"), (rev["validity_months"], "Validity (months)"),
                         (rev["expected_strength"], "Expected deployment strength"), (rev["weekly_advance_per_person"], "Weekly advance per person"),
                         (rev["sd_pct"], "Security deposit (%)"), (wo["in_charge_id"], "Project manager in charge")):
        if value is None or value == "":
            raise RuleError("%s is required" % label)
    ws.check_items(items)
    if wo.get("weekly_billing") and not any(i["basis"] == ws.NMR for i in items):
        raise RuleError("Weekly billing is for daily-wage labour: add a manpower item, or switch weekly billing off")
    wh = db.row(ctx.conn, "SELECT status FROM lb_work_heads WHERE id=?", (wo["work_head_id"],))
    if wh["status"] != "active":
        raise RuleError("This work head is closed: no new work order can be raised on it")
    vendor = db.row(ctx.conn, "SELECT name, status FROM lb_vendors WHERE id=?", (wo["vendor_id"],))
    if vendor["status"] == "blocked":
        raise RuleError("%s is blocked and cannot be given a work order" % vendor["name"])
    for i in items:
        if i["basis"] == ws.NMR and i["hours_per_day"] not in ws.SHIFT_HOURS:
            raise RuleError("%s: say whether one man-day is 8 or 12 hours" % i["category_name"])
        if i["basis"] == ws.PRW and not db.row(ctx.conn, "SELECT 1 FROM lb_sub_heads WHERE id=? AND active=1", (i["sub_head_id"],)):
            raise RuleError("%s is no longer in use: remove it from the work order" % i["sub_head_name"])
        if i["basis"] != ws.PRW and not db.row(ctx.conn, "SELECT 1 FROM lb_labour_categories WHERE id=? AND active=1", (i["labour_category_id"],)):
            raise RuleError("%s is no longer in use: remove it from the work order" % i["category_name"])


def submit(ctx: Ctx, wo_id: str) -> dict:
    """Sends a draft on its way. Within the submitter's own limit it becomes active at once; otherwise it
    waits on the nearest person above whose limit covers its value."""
    wo = _wo(ctx, wo_id)
    a = acc.load(ctx)
    acc.need(a, scope.WO_SUBMIT, wo["site_id"], "submit work orders")
    _draft_guard_status(ctx, wo["site_id"])
    ws.check_can_submit(wo["status"])
    rev = _revision(ctx, wo)
    items = _items(ctx, rev["id"])
    _complete(ctx, wo, rev, items)
    value = ws.total(items)
    if ws.expiry_date(dt.date.fromisoformat(wo["start_date"]), rev["validity_months"]) < core.today():
        raise RuleError("With this start date and validity the work order has already expired. Correct the start date or the validity.")
    r = routing.route(ctx.id, value, ctx.members, limits(ctx))
    number = wo["number"] or _next_number(ctx, wo["site_id"])
    now = core.now()
    core.add_involved(ctx.conn, "lb_work_orders", wo["id"], ctx.id)
    if r.direct:
        ctx.conn.execute("UPDATE lb_work_orders SET number=?, status='active', current_revision_id=?, waiting_on=NULL, submitted_by=?, submitted_at=?, decided_by=?, decided_at=?, last_remarks=NULL, updated_at=? WHERE id=?",
                         (number, rev["id"], ctx.id, now, ctx.id, now, now, wo["id"]))
        ctx.conn.execute("UPDATE lb_wo_revisions SET status='approved', value=?, approved_by=?, approved_at=? WHERE id=?", (inputs.db_num(value), ctx.id, now, rev["id"]))
        core.log(ctx.conn, ENTITY, wo["id"], ctx.id, "Issued within own limit", "Value Rs. %s" % core.inr(value))
        core.emit(ctx, "labour.wo.activated", ENTITY, wo["id"], ctx.id, ctx.company_id, number=number, value=float(value), direct=True)
        above = [m.id for m in _chain(ctx, ctx.id)]
        core.notify(ctx.conn, above[:1], "Work order %s (Rs. %s) was issued by %s within their limit" % (number, core.inr(value), ctx.me.name), _link(wo["id"]))
        _tell_team(ctx, wo, "Work order %s is active" % number)
    else:
        ctx.conn.execute("UPDATE lb_work_orders SET number=?, status='pending_approval', waiting_on=?, submitted_by=?, submitted_at=?, last_remarks=NULL, updated_at=? WHERE id=?",
                         (number, r.approver.id, ctx.id, now, now, wo["id"]))
        ctx.conn.execute("UPDATE lb_wo_revisions SET status='pending_approval', value=? WHERE id=?", (inputs.db_num(value), rev["id"]))
        skipped = "; passing over %s (above their limit)" % ", ".join(m.name for m in r.skipped) if r.skipped else ""
        core.log(ctx.conn, ENTITY, wo["id"], ctx.id, "Submitted for approval to %s" % r.approver.name, "Value Rs. %s%s" % (core.inr(value), skipped))
        core.emit(ctx, "labour.wo.submitted", ENTITY, wo["id"], ctx.id, ctx.company_id, number=number, value=float(value), approver=r.approver.id)
        core.notify(ctx.conn, [r.approver.id], "Work order %s (Rs. %s) is waiting for your approval" % (number, core.inr(value)), _link(wo["id"]))
    return _detail(ctx, a, _wo(ctx, wo["id"]))


def _draft_guard_status(ctx: Ctx, site_id: str) -> None:
    site = db.row(ctx.conn, "SELECT * FROM sites WHERE id=?", (site_id,))
    if team.project_status(site) != "active":
        raise RuleError("This project is %s, so no work order can be raised or changed on it" % team.STATUS_NAMES[team.project_status(site)].lower())


def _chain(ctx: Ctx, member_id: str) -> list:
    from ..domain.hierarchy import chain_above
    return chain_above(member_id, ctx.members)


def _link(wo_id: str) -> str:
    return "#/labour/work-orders/" + wo_id


def _tell_team(ctx: Ctx, wo: dict, text: str) -> None:
    """Tells the people working on it: creator, submitter, in-charge and the assigned engineers."""
    who = {wo["created_by"], wo["submitted_by"], wo["in_charge_id"]} | set(_engineers(ctx, wo["id"]))
    core.notify(ctx.conn, who, text, _link(wo["id"]), skip=ctx.id)


def _pending(ctx: Ctx, wo_id: str) -> tuple[dict, dict, Decimal]:
    wo = _wo(ctx, wo_id)
    if not (_may_view(ctx, acc.load(ctx), wo) or _is_above_the_raiser(ctx, wo)):
        raise NotFound("Work order not found")
    ws.check_can_decide(wo["status"])
    rev = _revision(ctx, wo)
    return wo, rev, Decimal(str(rev["value"]))


def approve(ctx: Ctx, wo_id: str, remarks=None) -> dict:
    wo, rev, value = _pending(ctx, wo_id)
    routing.can_decide(ctx.id, wo["waiting_on"], value, limits(ctx))
    _open_for_decisions(ctx, wo, approving=True)
    vendor = db.row(ctx.conn, "SELECT name, status FROM lb_vendors WHERE id=?", (wo["vendor_id"],))
    if vendor["status"] == "blocked":
        raise RuleError("%s has been blocked by Accounts, so this work order cannot be approved. Return it or ask Accounts." % vendor["name"])
    note = inputs.text(remarks, "Remarks", 1000)
    now = core.now()
    ctx.conn.execute("UPDATE lb_work_orders SET status='active', current_revision_id=?, waiting_on=NULL, decided_by=?, decided_at=?, last_remarks=?, updated_at=? WHERE id=?",
                     (rev["id"], ctx.id, now, note, now, wo["id"]))
    ctx.conn.execute("UPDATE lb_wo_revisions SET status='approved', approved_by=?, approved_at=? WHERE id=?", (ctx.id, now, rev["id"]))
    core.add_involved(ctx.conn, "lb_work_orders", wo["id"], ctx.id)
    core.log(ctx.conn, ENTITY, wo["id"], ctx.id, "Approved", note)
    core.emit(ctx, "labour.wo.activated", ENTITY, wo["id"], ctx.id, ctx.company_id, number=wo["number"], value=float(value), direct=False)
    _tell_team(ctx, wo, "Work order %s was approved by %s and is active" % (wo["number"], ctx.me.name))
    return _detail(ctx, acc.load(ctx), _wo(ctx, wo["id"]))


def send_back(ctx: Ctx, wo_id: str, remarks) -> dict:
    """Returns a work order to draft with a comment, which is compulsory."""
    wo, rev, value = _pending(ctx, wo_id)
    routing.can_decide(ctx.id, wo["waiting_on"], value, limits(ctx))
    _open_for_decisions(ctx, wo)
    note = inputs.text(remarks, "A comment saying what to change", 1000, required=True)
    now = core.now()
    ctx.conn.execute("UPDATE lb_work_orders SET status='draft', waiting_on=NULL, decided_by=?, decided_at=?, last_remarks=?, updated_at=? WHERE id=?", (ctx.id, now, note, now, wo["id"]))
    ctx.conn.execute("UPDATE lb_wo_revisions SET status='draft' WHERE id=?", (rev["id"],))
    core.add_involved(ctx.conn, "lb_work_orders", wo["id"], ctx.id)
    core.log(ctx.conn, ENTITY, wo["id"], ctx.id, "Returned", note)
    core.emit(ctx, "labour.wo.returned", ENTITY, wo["id"], ctx.id, ctx.company_id, number=wo["number"], remarks=note)
    core.notify(ctx.conn, [wo["created_by"], wo["submitted_by"]], "Work order %s was returned by %s: %s" % (wo["number"], ctx.me.name, note[:120]), _link(wo["id"]), skip=ctx.id)
    return _detail(ctx, acc.load(ctx), _wo(ctx, wo["id"]))


def take_over(ctx: Ctx, wo_id: str, remarks) -> dict:
    """Someone above the person it is waiting on takes the decision themselves, saying why."""
    wo, rev, value = _pending(ctx, wo_id)
    routing.can_take_over(ctx.id, wo["waiting_on"], value, ctx.members, limits(ctx))
    _open_for_decisions(ctx, wo)
    note = inputs.text(remarks, "A reason for taking this over", 1000, required=True)
    was = wo["waiting_on"]
    ctx.conn.execute("UPDATE lb_work_orders SET waiting_on=?, updated_at=? WHERE id=?", (ctx.id, core.now(), wo["id"]))
    core.add_involved(ctx.conn, "lb_work_orders", wo["id"], ctx.id)
    core.add_involved(ctx.conn, "lb_work_orders", wo["id"], was)
    core.log(ctx.conn, ENTITY, wo["id"], ctx.id, "Taken over from %s" % _name(ctx, was), note)
    core.emit(ctx, "labour.wo.taken_over", ENTITY, wo["id"], ctx.id, ctx.company_id, number=wo["number"], taken_from=was, remarks=note)
    core.notify(ctx.conn, [was, wo["submitted_by"]], "%s took over work order %s" % (ctx.me.name, wo["number"]), _link(wo["id"]), skip=ctx.id)
    return _detail(ctx, acc.load(ctx), _wo(ctx, wo["id"]))


def cancel(ctx: Ctx, wo_id: str, remarks) -> dict:
    """Cancels a work order. Possible only while no labour has been recorded against it."""
    wo = _wo(ctx, wo_id)
    a = acc.load(ctx)
    acc.need(a, scope.WO_SUBMIT, wo["site_id"], "cancel work orders")
    _open_for_decisions(ctx, wo)
    ws.check_can_cancel(wo["status"], bool(wo["number"]), has_records(ctx, wo["id"]))
    note = inputs.text(remarks, "A reason for cancelling", 1000, required=True)
    was = wo["waiting_on"]
    ctx.conn.execute("UPDATE lb_work_orders SET status='cancelled', waiting_on=NULL, last_remarks=?, updated_at=? WHERE id=?", (note, core.now(), wo["id"]))
    core.log(ctx.conn, ENTITY, wo["id"], ctx.id, "Cancelled", note)
    core.emit(ctx, "labour.wo.cancelled", ENTITY, wo["id"], ctx.id, ctx.company_id, number=wo["number"], remarks=note, was=wo["status"])
    who = {wo["created_by"], wo["submitted_by"], wo["decided_by"], was} | set(_engineers(ctx, wo["id"]))
    core.notify(ctx.conn, who, "Work order %s was cancelled by %s" % (wo["number"], ctx.me.name), _link(wo["id"]), skip=ctx.id)
    return _detail(ctx, a, _wo(ctx, wo["id"]))


# ------------------------------------------------------------------ site engineers
def set_engineers(ctx: Ctx, wo_id: str, data: dict) -> dict:
    """Sets which Site Engineers enter daily labour for this work order. The PM can change it at any time."""
    wo = _wo(ctx, wo_id)
    a = acc.load(ctx)
    acc.need(a, scope.WO_ASSIGN, wo["site_id"], "assign site engineers")
    if not ws.can_assign_engineers(wo["status"]):
        raise RuleError("Engineers cannot be changed on a work order that is %s" % ws.STATUS_NAMES[wo["status"]].lower())
    _open_for_decisions(ctx, wo)
    if not isinstance(data.get("member_ids"), list):
        raise RuleError("The engineers were not sent in the expected form. Reload the page and try again.")
    want = list(dict.fromkeys(core.ids_in(data.get("member_ids"), "engineers")))
    on_project = {r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_project_members WHERE site_id=? AND role='site_engineer' AND active=1", (wo["site_id"],))}
    for m in want:
        if m not in on_project or m not in ctx.members or not ctx.members[m].active:
            raise RuleError("Choose site engineers who are on this project's labour team")
    have = set(_engineers(ctx, wo["id"]))
    now = core.now()
    for m in have - set(want):
        ctx.conn.execute("UPDATE lb_wo_engineers SET removed_at=? WHERE wo_id=? AND member_id=? AND removed_at IS NULL", (now, wo["id"], m))
    for m in [m for m in dict.fromkeys(want) if m not in have]:
        ctx.conn.execute("INSERT INTO lb_wo_engineers(id, wo_id, member_id, assigned_by, assigned_at) VALUES (?,?,?,?,?)", (db.new_id(), wo["id"], m, ctx.id, now))
    if have != set(want):
        names = lambda ids: ", ".join(sorted(_name(ctx, i) or "?" for i in ids)) or "nobody"
        core.log(ctx.conn, ENTITY, wo["id"], ctx.id, "Site engineers set to %s" % names(want), "Before: %s" % names(have))
        core.emit(ctx, "labour.wo.engineers_changed", ENTITY, wo["id"], ctx.id, ctx.company_id, number=wo["number"], old=sorted(have), new=sorted(set(want)))
        if wo["status"] == ws.ACTIVE:
            core.notify(ctx.conn, set(want) - have, "You enter daily labour for work order %s" % wo["number"], _link(wo["id"]), skip=ctx.id)
    return _detail(ctx, a, _wo(ctx, wo["id"]))


def form_options(ctx: Ctx, site_id: str) -> dict:
    """What the work order form needs for one project: its work heads with sub-heads, vendors, categories and PMs."""
    a = acc.load(ctx)
    acc.need(a, scope.WO_DRAFT, site_id, "draft work orders")
    heads = db.rows(ctx.conn, """SELECT w.id, n.name, w.status FROM lb_work_heads w JOIN lb_work_head_names n ON n.id=w.name_id
                                 WHERE w.site_id=? AND w.company_id=? ORDER BY lower(n.name)""", (site_id, ctx.company_id))
    for hd in heads:
        hd["sub_heads"] = [{"id": s["id"], "name": s["name"], "unit": s["unit"], "boq_quantity": float(s["boq_quantity"])} for s in
                           db.rows(ctx.conn, "SELECT * FROM lb_sub_heads WHERE work_head_id=? AND active=1 ORDER BY lower(name)", (hd["id"],))]
    pms = [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_project_members WHERE site_id=? AND role='pm' AND active=1", (site_id,))]
    site = db.row(ctx.conn, "SELECT * FROM sites WHERE id=?", (site_id,))
    return {"project_status": team.project_status(site), "project_status_name": team.STATUS_NAMES[team.project_status(site)],
            "work_heads": heads,
            "vendors": db.rows(ctx.conn, "SELECT id, code, name, status FROM lb_vendors WHERE company_id=? AND status<>'blocked' ORDER BY lower(name)", (ctx.company_id,)),
            "categories": db.rows(ctx.conn, "SELECT id, name FROM lb_labour_categories WHERE company_id=? AND active=1 ORDER BY sort_order, lower(name)", (ctx.company_id,)),
            "pms": [{"id": m, "name": _name(ctx, m)} for m in pms if m in ctx.members and ctx.members[m].active],
            "engineers": [{"id": r["member_id"], "name": _name(ctx, r["member_id"])} for r in
                          db.rows(ctx.conn, "SELECT member_id FROM lb_project_members WHERE site_id=? AND role='site_engineer' AND active=1", (site_id,))
                          if r["member_id"] in ctx.members and ctx.members[r["member_id"]].active],
            "default_sd_pct": masters.setting(ctx, ctx.company_id, "default_sd_pct"),
            "bases": [[k, v] for k, v in ws.BASIS_NAMES.items()]}
