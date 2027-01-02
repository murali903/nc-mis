"""Daily labour entry: what each Site Engineer records, each day, for each work order.

One entry per engineer per work order per day, with one line per labour category. A vendor's figure
for the day is the sum of its engineers' entries. Confirmation, locking, revisions and the DLR
itself are in dlr.py; the rules are in rules/dlr_state.py and rules/mandays.py.

Who enters what:
  * A Site Engineer enters only for work orders assigned to him, as himself.
  * A PM or QS fills an entry only on behalf of an assigned engineer (both names are kept), never
    under their own name: an entry always belongs to a Site Engineer (decision T33).
  * A vendor on site before its work order is approved is recorded as a provisional entry, against
    an existing vendor and a work head. Nobody creates a vendor from here.
"""
from __future__ import annotations

import datetime as dt

from .. import core, db
from ..core import Ctx, Forbidden, NotFound
from ..domain.hierarchy import chain_above
from ..domain.model import RuleError
from . import access as acc
from . import inputs, masters, team
from .rules import dlr_state as ds
from .rules import mandays, scope
from .rules import wo_state as ws

COUNTS = ("prw_full", "prw_half", "nmr_full", "nmr_half")
MAX_LINES = 60


# ------------------------------------------------------------------ the day
def parse_day(value, label: str = "Date") -> dt.date:
    iso = inputs.date(value, label)
    if iso is None:
        raise RuleError("%s is required" % label)
    return dt.date.fromisoformat(iso)


def _site(ctx: Ctx, site_id) -> dict:
    site = db.row(ctx.conn, "SELECT * FROM sites WHERE id=? AND company_id=?", (site_id if isinstance(site_id, str) else "", ctx.company_id))
    if not site:
        raise NotFound("Project not found")
    return site


def day_row(ctx: Ctx, site_id: str, day: dt.date) -> dict | None:
    return db.row(ctx.conn, "SELECT * FROM lb_attendance_days WHERE site_id=? AND day=?", (site_id, day.isoformat()))


NO_WORK_DAYS_BACK = 14         # the same window the "Missing DLR" list looks back over


def _open_day(ctx: Ctx, site: dict, day: dt.date, back: int | None = None) -> dict:
    """The day's row, created if this is its first entry. Refuses a closed project and a date that cannot be entered."""
    if team.project_status(site) == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    row = day_row(ctx, site["id"], day)
    back = int(masters.setting(ctx, ctx.company_id, "backdate_days")) if back is None else back
    ds.check_date(day, core.today(), back, row is not None)
    if row:
        return row
    did, now = db.new_id(), core.now()
    ctx.conn.execute("INSERT INTO lb_attendance_days(id, company_id, site_id, day, status, created_at, updated_at) VALUES (?,?,?,?,'open',?,?)",
                     (did, ctx.company_id, site["id"], day.isoformat(), now, now))
    return db.row(ctx.conn, "SELECT * FROM lb_attendance_days WHERE id=?", (did,))


def _touch_day(ctx: Ctx, day_id: str) -> None:
    ctx.conn.execute("UPDATE lb_attendance_days SET updated_at=? WHERE id=?", (core.now(), day_id))


def has_entries(ctx: Ctx, day_id: str) -> bool:
    return db.row(ctx.conn, "SELECT 1 FROM lb_attendance_entries WHERE day_id=? LIMIT 1", (day_id,)) is not None


# ------------------------------------------------------------------ work orders and people
def active_work_orders(ctx: Ctx, site_id: str, on: dt.date | None = None) -> list[dict]:
    """Active work orders of a project (expired ones included: attendance continues on them), with what entry needs to know.

    With `on`, only those that had started by that date: an older day is not held up by a newer work order."""
    rows = db.rows(ctx.conn, """SELECT w.id, w.number, w.vendor_id, w.work_head_id, w.current_revision_id, w.start_date, v.name vendor, n.name work_head, r.expected_strength
                                FROM lb_work_orders w JOIN lb_vendors v ON v.id=w.vendor_id JOIN lb_work_heads h ON h.id=w.work_head_id
                                JOIN lb_work_head_names n ON n.id=h.name_id JOIN lb_wo_revisions r ON r.id=w.current_revision_id
                                WHERE w.site_id=? AND w.company_id=? AND w.status='active' ORDER BY lower(v.name), w.number""", (site_id, ctx.company_id))
    on_team = {r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_project_members WHERE site_id=? AND role='site_engineer' AND active=1", (site_id,))}
    for w in rows:
        items = db.rows(ctx.conn, "SELECT basis, labour_category_id, hours_per_day FROM lb_wo_items WHERE revision_id=? AND basis<>'prw'", (w["current_revision_id"],))
        w["nmr_hours"] = {i["labour_category_id"]: i["hours_per_day"] for i in items if i["basis"] == ws.NMR and i["hours_per_day"]}
        w["nmr_categories"] = [i["labour_category_id"] for i in items if i["basis"] == ws.NMR]
        w["ot_categories"] = [i["labour_category_id"] for i in items if i["basis"] == ws.NMR_OT]
        w["engineers"] = [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_wo_engineers WHERE wo_id=? AND removed_at IS NULL ORDER BY assigned_at", (w["id"],))
                          if r["member_id"] in ctx.members and ctx.members[r["member_id"]].active and r["member_id"] in on_team]
        w["needs_activity_note"] = len(w["engineers"]) > 1
        del w["current_revision_id"]
    if on is not None:
        started = {r["id"] for r in db.rows(ctx.conn, "SELECT id FROM lb_work_orders WHERE site_id=? AND (start_date IS NULL OR start_date<=?)", (site_id, on.isoformat()))}
        rows = [w for w in rows if w["id"] in started]
    return rows


def allowed_categories(ctx: Ctx, wo_id) -> tuple[set, set]:
    """(categories that may be recorded on daily wages, categories that may have overtime) on a work order as it stands now."""
    if not wo_id:
        return set(), set()
    items = db.rows(ctx.conn, """SELECT i.basis, i.labour_category_id FROM lb_wo_items i JOIN lb_work_orders w ON w.current_revision_id=i.revision_id
                                 WHERE w.id=? AND i.basis<>'prw'""", (wo_id,))
    return {i["labour_category_id"] for i in items if i["basis"] == ws.NMR}, {i["labour_category_id"] for i in items if i["basis"] == ws.NMR_OT}


def _name(ctx: Ctx, member_id) -> str | None:
    m = ctx.members.get(member_id) if member_id else None
    return m.name if m else None


def confirmer_for(ctx: Ctx, engineer_id: str) -> str:
    """Who confirms this engineer's entries: the nearest active person above him (decision A1.3)."""
    above = chain_above(engineer_id, ctx.members)
    if not above:
        raise RuleError("%s reports to nobody, so there is no one to confirm their labour entries. Ask the administrator to set the reporting line." % ctx.members[engineer_id].name)
    return above[0].id


def _who(ctx: Ctx, a: scope.Access, site_id: str, engineer_id, assigned: list[str]) -> tuple[str, str | None]:
    """(engineer the entry belongs to, on whose behalf it is entered) for this caller."""
    acc.need(a, scope.ENTRY_ENTER, site_id, "enter daily labour")
    behalf = a.can(scope.ENTRY_ON_BEHALF, site_id)
    if engineer_id in (None, "", ctx.id):
        if ctx.id not in assigned:
            if behalf:      # an entry always belongs to an assigned engineer, or the same labour could be counted twice
                raise RuleError("This work order is not assigned to you. Open the DLR status board and use Fill on behalf for its site engineer.")
            raise Forbidden("This work order is not assigned to you")
        return ctx.id, None
    if not behalf:
        raise Forbidden("Only the project manager or QS can enter on someone else's behalf")
    if not isinstance(engineer_id, str) or engineer_id not in assigned:
        raise RuleError("Choose a site engineer who is assigned to this work order")
    return engineer_id, engineer_id


# ------------------------------------------------------------------ lines
MAX_OT_PER_WORKER = 16          # hours of overtime one daily-wage worker can be given in a day


def _clean_lines(ctx: Ctx, raw, nmr_ok: set, ot_ok: set, has_order: bool = True) -> list[dict]:
    rows = core.rows_in(raw, "labour lines", MAX_LINES)
    cats = {c["id"]: c for c in db.rows(ctx.conn, "SELECT id, name, active FROM lb_labour_categories WHERE company_id=?", (ctx.company_id,))}
    out, seen = [], set()
    for r in rows:
        cid = r.get("labour_category_id")
        if not isinstance(cid, str) or cid not in cats:
            raise RuleError("Choose a labour category from the list")
        name = cats[cid]["name"]
        line = {"labour_category_id": cid}
        for k in COUNTS:
            line[k] = inputs.whole(r.get(k) if r.get(k) not in (None, "") else 0, "%s count" % name, 0, 5000)
        ot = r.get("nmr_ot_hours")
        line["nmr_ot_hours"] = inputs.quantity(ot if ot not in (None, "") else 0, "%s overtime hours" % name).quantize(inputs.Decimal("0.01"))
        if line["nmr_ot_hours"] > 9999:
            raise RuleError("%s overtime hours is too large" % name)
        if not mandays.has_any(line):
            continue                                              # a row left at zero records nobody
        if cid in seen:
            raise RuleError("%s appears twice: put all its workers on one line" % name)
        seen.add(cid)
        if not cats[cid]["active"]:
            raise RuleError("%s is no longer in use" % name)
        if not has_order and (line["nmr_full"] or line["nmr_half"] or line["nmr_ot_hours"] > 0):
            raise RuleError("Daily-wage workers and overtime cannot be recorded for a vendor with no work order yet")
        if (line["nmr_full"] or line["nmr_half"]) and cid not in nmr_ok:
            raise RuleError("%s cannot be recorded on daily wages: the work order has no manpower item for it" % name)
        if line["nmr_ot_hours"] > 0 and cid not in ot_ok:
            raise RuleError("%s overtime cannot be recorded: the work order has no overtime item for it" % name)
        workers = line["nmr_full"] + line["nmr_half"]
        if line["nmr_ot_hours"] > 0 and not workers:
            raise RuleError("%s overtime needs the daily-wage workers who did it: enter their count as well" % name)
        if line["nmr_ot_hours"] > MAX_OT_PER_WORKER * workers:
            raise RuleError("%s overtime is more than %d hours a worker. Check the hours." % (name, MAX_OT_PER_WORKER))
        out.append(line)
    return out


def _write(ctx: Ctx, entry_id: str, lines: list[dict]) -> None:
    ctx.conn.execute("DELETE FROM lb_attendance_lines WHERE entry_id=?", (entry_id,))
    for ln in lines:
        ctx.conn.execute("INSERT INTO lb_attendance_lines(id, entry_id, labour_category_id, prw_full, prw_half, nmr_full, nmr_half, nmr_ot_hours) VALUES (?,?,?,?,?,?,?,?)",
                         (db.new_id(), entry_id, ln["labour_category_id"], ln["prw_full"], ln["prw_half"], ln["nmr_full"], ln["nmr_half"], inputs.db_num(ln["nmr_ot_hours"])))


def lines_of(ctx: Ctx, entry_id: str) -> list[dict]:
    rows = db.rows(ctx.conn, """SELECT l.labour_category_id, c.name, l.prw_full, l.prw_half, l.nmr_full, l.nmr_half, l.nmr_ot_hours
                                FROM lb_attendance_lines l JOIN lb_labour_categories c ON c.id=l.labour_category_id
                                WHERE l.entry_id=? ORDER BY c.sort_order, lower(c.name)""", (entry_id,))
    for r in rows:
        r["nmr_ot_hours"] = float(r["nmr_ot_hours"])
    return rows


def entry_out(ctx: Ctx, e: dict) -> dict:
    lines = lines_of(ctx, e["id"])
    t = mandays.totals(lines)
    return {"id": e["id"], "wo_id": e["wo_id"], "vendor_id": e["vendor_id"], "work_head_id": e["work_head_id"],
            "engineer_id": e["engineer_id"], "engineer_name": _name(ctx, e["engineer_id"]),
            "entered_by_name": _name(ctx, e["entered_by"]), "on_behalf_of_name": _name(ctx, e["on_behalf_of"]),
            "activity_note": e["activity_note"], "nmr_purpose": e["nmr_purpose"], "no_labour": bool(e["no_labour"]), "provisional": bool(e["provisional"]),
            "confirmed": e["confirmed_at"] is not None, "confirmer_name": _name(ctx, e["confirmer_id"]), "confirmed_by_name": _name(ctx, e["confirmed_by"]),
            "lines": lines, "man_days_prw": float(t["prw"]), "man_days_nmr": float(t["nmr"]), "man_days": float(t["total"]),
            "ot_hours": float(t["ot_hours"]), "headcount": t["headcount"], "updated_at": e["updated_at"]}


# ------------------------------------------------------------------ saving an entry
def save_entry(ctx: Ctx, data: dict) -> dict:
    """Records, or changes, one engineer's count for one work order on one day."""
    a = acc.load(ctx)
    site = _site(ctx, data.get("site_id"))
    day = parse_day(data.get("day"))
    wo_id = inputs.ident(data.get("wo_id"), "a work order")
    wo = next((w for w in active_work_orders(ctx, site["id"]) if w["id"] == wo_id), None)
    if not wo:
        acc.need(a, scope.ENTRY_ENTER, site["id"], "enter daily labour")
        raise RuleError("Labour can be entered only against an active work order of this project")
    was = day_row(ctx, site["id"], day)
    target = data.get("engineer_id")
    had = was and isinstance(target, str) and db.row(ctx.conn, "SELECT 1 FROM lb_attendance_entries WHERE day_id=? AND wo_id=? AND engineer_id=?", (was["id"], wo["id"], target))
    # an engineer taken off the work order after entering: the PM or QS can still correct what he entered
    engineer, behalf = _who(ctx, a, site["id"], target, wo["engineers"] + ([target] if had else []))
    if wo["start_date"] and day.isoformat() < wo["start_date"]:
        raise RuleError("Work order %s starts on %s. Labour before that date is entered as a provisional vendor." % (wo["number"], wo["start_date"]))
    d = _open_day(ctx, site, day)
    cur = db.row(ctx.conn, "SELECT * FROM lb_attendance_entries WHERE day_id=? AND wo_id=? AND engineer_id=?", (d["id"], wo["id"], engineer))
    if not cur:
        # the same vendor entered as provisional earlier in the day: that entry becomes this one, so it is not counted twice
        prov = db.row(ctx.conn, "SELECT * FROM lb_attendance_entries WHERE day_id=? AND wo_id IS NULL AND vendor_id=? AND work_head_id=? AND engineer_id=?", (d["id"], wo["vendor_id"], wo["work_head_id"], engineer))
        if prov:
            ds.check_can_enter(d["status"], prov["confirmed_at"] is not None)
            ctx.conn.execute("UPDATE lb_attendance_entries SET wo_id=?, provisional=0 WHERE id=?", (wo["id"], prov["id"]))
            cur = db.row(ctx.conn, "SELECT * FROM lb_attendance_entries WHERE id=?", (prov["id"],))
    ds.check_can_enter(d["status"], bool(cur and cur["confirmed_at"]))
    no_labour = inputs.flag(data.get("no_labour"))
    if no_labour and core.rows_in(data.get("lines"), "labour lines", MAX_LINES):
        raise RuleError('"No labour today" cannot be saved together with a count. Send one or the other.')
    lines = [] if no_labour else _clean_lines(ctx, data.get("lines"), set(wo["nmr_categories"]), set(wo["ot_categories"]))
    if not no_labour and not lines:
        raise RuleError('Enter at least one worker, or mark "No labour today"')
    note = inputs.text(data.get("activity_note"), "Work location / activity", 300)
    if wo["needs_activity_note"] and not no_labour and not note:
        raise RuleError("Work location / activity is required: more than one engineer enters for this vendor, so each says where his workers are")
    any_nmr = any(ln["nmr_full"] or ln["nmr_half"] or ln["nmr_ot_hours"] > 0 for ln in lines)
    purpose = inputs.text(data.get("nmr_purpose"), "What the daily-wage workers were used for", 300)
    if any_nmr and not purpose:
        raise RuleError("Say what the daily-wage workers were used for")
    eid = _upsert(ctx, d, cur, wo_id=wo["id"], vendor_id=wo["vendor_id"], work_head_id=wo["work_head_id"], engineer=engineer, behalf=behalf,
                  note=note, purpose=purpose if any_nmr else None, no_labour=no_labour, provisional=False, lines=lines)
    return entry_out(ctx, db.row(ctx.conn, "SELECT * FROM lb_attendance_entries WHERE id=?", (eid,)))


def _upsert(ctx: Ctx, d: dict, cur: dict | None, *, wo_id, vendor_id, work_head_id, engineer, behalf, note, purpose, no_labour, provisional, lines) -> str:
    now = core.now()
    if cur:
        eid = cur["id"]
        old = {"lines": lines_of(ctx, eid), "no_labour": bool(cur["no_labour"]), "activity_note": cur["activity_note"], "nmr_purpose": cur["nmr_purpose"]}
        ctx.conn.execute("UPDATE lb_attendance_entries SET entered_by=?, on_behalf_of=?, activity_note=?, nmr_purpose=?, no_labour=?, updated_at=? WHERE id=?",
                         (ctx.id, behalf, note, purpose, 1 if no_labour else 0, now, eid))
        last = db.row(ctx.conn, "SELECT action FROM timeline WHERE entity_type='lb_entry' AND entity_id=? ORDER BY id DESC LIMIT 1", (eid,))
        if last and last["action"] == "Returned":
            core.log(ctx.conn, "lb_entry", eid, ctx.id, "Corrected")
    else:
        eid, old = db.new_id(), None
        ctx.conn.execute("""INSERT INTO lb_attendance_entries(id, company_id, day_id, wo_id, vendor_id, work_head_id, engineer_id, entered_by, on_behalf_of, activity_note,
                                                              nmr_purpose, no_labour, provisional, confirmer_id, created_at, updated_at)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (eid, ctx.company_id, d["id"], wo_id, vendor_id, work_head_id, engineer, ctx.id, behalf, note, purpose, 1 if no_labour else 0,
                          1 if provisional else 0, confirmer_for(ctx, engineer), now, now))
    _write(ctx, eid, lines)
    _touch_day(ctx, d["id"])
    new = {"lines": lines_of(ctx, eid), "no_labour": no_labour, "activity_note": note, "nmr_purpose": purpose}
    if old != new:
        core.emit(ctx, "labour.entry.saved" if old is None else "labour.entry.changed", "lb_entry", eid, ctx.id, ctx.company_id,
                  site_id=d["site_id"], day=d["day"], wo_id=wo_id, engineer=engineer, on_behalf_of=behalf, old=old, new=new)
    return eid


# ------------------------------------------------------------------ provisional entries (vendor on site, no work order yet)
def save_provisional(ctx: Ctx, data: dict) -> dict:
    """Records headcount for a vendor whose work order is not approved yet. The vendor is picked from the list; none is created here."""
    a = acc.load(ctx)
    site = _site(ctx, data.get("site_id"))
    engineer, behalf = ctx.id, None
    acc.need(a, scope.ENTRY_ENTER, site["id"], "enter daily labour")
    if data.get("engineer_id") not in (None, "", ctx.id):
        if not a.can(scope.ENTRY_ON_BEHALF, site["id"]):
            raise Forbidden("Only the project manager or QS can enter on someone else's behalf")
        engineer = behalf = inputs.ident(data.get("engineer_id"), "a site engineer")
        if acc.for_member(ctx, engineer).project_roles.get(site["id"]) != scope.SITE_ENGINEER:
            raise RuleError("Choose a site engineer of this project")
    elif a.project_roles.get(site["id"]) != scope.SITE_ENGINEER:
        raise RuleError("An entry belongs to a site engineer. Open the DLR status board and use Fill on behalf.")
    day = parse_day(data.get("day"))
    vendor = db.row(ctx.conn, "SELECT id, name, status FROM lb_vendors WHERE id=? AND company_id=?", (inputs.ident(data.get("vendor_id"), "a vendor"), ctx.company_id))
    if not vendor or vendor["status"] == "blocked":
        raise RuleError("Choose a vendor from the list. A new vendor is added by the project manager, QS or Accounts.")
    wh = db.row(ctx.conn, "SELECT id, site_id, status FROM lb_work_heads WHERE id=? AND company_id=?", (inputs.ident(data.get("work_head_id"), "a work head"), ctx.company_id))
    if not wh or wh["site_id"] != site["id"] or wh["status"] != "active":
        raise RuleError("Choose an active work head of this project")
    if db.row(ctx.conn, "SELECT 1 FROM lb_work_orders WHERE site_id=? AND vendor_id=? AND work_head_id=? AND status='active'", (site["id"], vendor["id"], wh["id"])):
        raise RuleError("%s already has an active work order under this work head: enter the labour against it" % vendor["name"])
    d = _open_day(ctx, site, day)
    cur = db.row(ctx.conn, "SELECT * FROM lb_attendance_entries WHERE day_id=? AND wo_id IS NULL AND vendor_id=? AND work_head_id=? AND engineer_id=?", (d["id"], vendor["id"], wh["id"], engineer))
    ds.check_can_enter(d["status"], bool(cur and cur["confirmed_at"]))
    lines = _clean_lines(ctx, data.get("lines"), set(), set(), has_order=False)
    if not lines:
        raise RuleError("Enter at least one worker")
    eid = _upsert(ctx, d, cur, wo_id=None, vendor_id=vendor["id"], work_head_id=wh["id"], engineer=engineer, behalf=behalf,
                  note=inputs.text(data.get("activity_note"), "Work location / activity", 300), purpose=None, no_labour=False, provisional=True, lines=lines)
    return entry_out(ctx, db.row(ctx.conn, "SELECT * FROM lb_attendance_entries WHERE id=?", (eid,)))


def delete_provisional(ctx: Ctx, entry_id) -> dict:
    """Removes a provisional entry made by mistake, while the day is open and nobody has confirmed it."""
    e = db.row(ctx.conn, "SELECT e.*, d.site_id, d.status day_status, d.day FROM lb_attendance_entries e JOIN lb_attendance_days d ON d.id=e.day_id WHERE e.id=? AND e.company_id=?",
               (entry_id if isinstance(entry_id, str) else "", ctx.company_id))
    if not e:
        raise NotFound("Entry not found")
    a = acc.load(ctx)
    acc.need(a, scope.ENTRY_ENTER, e["site_id"], "change daily labour")
    if team.project_status(_site(ctx, e["site_id"])) == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    if not e["provisional"]:
        raise RuleError('An entry against a work order is not removed: change it, or mark "No labour today"')
    if e["engineer_id"] != ctx.id and not a.can(scope.ENTRY_ON_BEHALF, e["site_id"]):
        raise Forbidden("This entry was made by someone else")
    ds.check_can_enter(e["day_status"], e["confirmed_at"] is not None)
    old = lines_of(ctx, e["id"])
    ctx.conn.execute("DELETE FROM lb_attendance_lines WHERE entry_id=?", (e["id"],))
    ctx.conn.execute("DELETE FROM lb_attendance_entries WHERE id=?", (e["id"],))
    core.emit(ctx, "labour.entry.removed", "lb_entry", e["id"], ctx.id, ctx.company_id, site_id=e["site_id"], day=e["day"], vendor_id=e["vendor_id"], old=old)
    return {"ok": True}


def attach_provisional(ctx: Ctx, wo_id) -> dict:
    """Attaches every provisional entry for a work order's vendor and work head to it, in one step, once it is active."""
    wo = db.row(ctx.conn, "SELECT * FROM lb_work_orders WHERE id=? AND company_id=?", (wo_id if isinstance(wo_id, str) else "", ctx.company_id))
    if not wo:
        raise NotFound("Work order not found")
    acc.need(acc.load(ctx), scope.WO_SUBMIT, wo["site_id"], "attach provisional entries")
    if team.project_status(_site(ctx, wo["site_id"])) == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    if wo["status"] != ws.ACTIVE:
        raise RuleError("Provisional entries can be attached only to an active work order")
    rows = db.rows(ctx.conn, """SELECT e.id, e.day_id, e.engineer_id, d.day FROM lb_attendance_entries e JOIN lb_attendance_days d ON d.id=e.day_id
                                WHERE d.site_id=? AND e.wo_id IS NULL AND e.vendor_id=? AND e.work_head_id=? ORDER BY d.day""", (wo["site_id"], wo["vendor_id"], wo["work_head_id"]))
    for r in rows:
        if db.row(ctx.conn, "SELECT 1 FROM lb_attendance_entries WHERE day_id=? AND wo_id=? AND engineer_id=?", (r["day_id"], wo["id"], r["engineer_id"])):
            raise RuleError("%s already has an entry against this work order on %s. Correct that day first." % (_name(ctx, r["engineer_id"]), r["day"]))
    for r in rows:
        ctx.conn.execute("UPDATE lb_attendance_entries SET wo_id=?, provisional=0, updated_at=? WHERE id=?", (wo["id"], core.now(), r["id"]))
    if rows:
        core.log(ctx.conn, "lb_wo", wo["id"], ctx.id, "Attached %d provisional labour entr%s" % (len(rows), "y" if len(rows) == 1 else "ies"),
                 "Days: %s to %s" % (rows[0]["day"], rows[-1]["day"]))
        core.emit(ctx, "labour.entries.attached", "lb_wo", wo["id"], ctx.id, ctx.company_id, number=wo["number"], entries=[r["id"] for r in rows])
    return {"attached": len(rows)}


def provisional_count(ctx: Ctx, wo: dict) -> int:
    """How many provisional entries are waiting to be attached to this work order."""
    return db.row(ctx.conn, """SELECT COUNT(*) n FROM lb_attendance_entries e JOIN lb_attendance_days d ON d.id=e.day_id
                               WHERE d.site_id=? AND e.wo_id IS NULL AND e.vendor_id=? AND e.work_head_id=?""", (wo["site_id"], wo["vendor_id"], wo["work_head_id"]))["n"]


# ------------------------------------------------------------------ no-work day
def set_no_work(ctx: Ctx, site_id, day, data: dict) -> dict:
    """Marks the whole project as not working on a date, with a reason; or (reason empty) removes the mark."""
    a = acc.load(ctx)
    site = _site(ctx, site_id)
    acc.need(a, scope.ENTRY_ON_BEHALF, site["id"], "mark a no-work day")
    day = parse_day(day)
    reason = data.get("reason")
    if reason in (None, ""):
        row = day_row(ctx, site["id"], day)
        if not row or row["status"] != ds.NO_WORK:
            raise RuleError("This date is not marked as a no-work day")
        ctx.conn.execute("UPDATE lb_attendance_days SET status='open', no_work_reason=NULL, no_work_note=NULL, no_work_by=NULL, updated_at=? WHERE id=?", (core.now(), row["id"]))
        core.emit(ctx, "labour.day.no_work_removed", "lb_day", row["id"], ctx.id, ctx.company_id, site_id=site["id"], day=day.isoformat())
        return day_summary(ctx, site["id"], day)
    reason = inputs.choice(reason, ds.NO_WORK_REASONS, "reason")
    note = inputs.text(data.get("note"), "Note", 300, required=(reason == "other"))
    d = _open_day(ctx, site, day, back=NO_WORK_DAYS_BACK)        # a day off is marked later than labour can be entered
    ds.check_can_mark_no_work(d["status"], has_entries(ctx, d["id"]))
    ctx.conn.execute("UPDATE lb_attendance_days SET status='no_work', no_work_reason=?, no_work_note=?, no_work_by=?, updated_at=? WHERE id=?", (reason, note, ctx.id, core.now(), d["id"]))
    core.emit(ctx, "labour.day.no_work", "lb_day", d["id"], ctx.id, ctx.company_id, site_id=site["id"], day=day.isoformat(), reason=reason, note=note)
    return day_summary(ctx, site["id"], day)


def day_summary(ctx: Ctx, site_id: str, day: dt.date) -> dict:
    row = day_row(ctx, site_id, day)
    entered = bool(row) and has_entries(ctx, row["id"])
    pending = bool(row) and db.row(ctx.conn, "SELECT 1 FROM lb_attendance_revisions WHERE day_id=? AND status='pending'", (row["id"],)) is not None
    shown = ds.shown_status(row["status"] if row else None, entered, pending)
    return {"day": day.isoformat(), "status": row["status"] if row else None, "shown_status": shown, "status_name": ds.status_name(shown, row["revision_no"] if row else 0),
            "revision_no": row["revision_no"] if row else 0,
            "no_work_reason": row["no_work_reason"] if row else None, "no_work_reason_name": ds.NO_WORK_REASONS.get(row["no_work_reason"]) if row and row["no_work_reason"] else None,
            "no_work_note": row["no_work_note"] if row else None, "locked_by_payment": bool(row and row["locked_by_list_id"])}


# ------------------------------------------------------------------ what a person sees for a day
def my_day(ctx: Ctx, site_id, day, engineer_id=None) -> dict:
    """The entry screen: the work orders this person enters for, what is already saved, and yesterday's counts to copy.

    A PM or QS may ask for an engineer's screen, to fill on his behalf."""
    a = acc.load(ctx)
    site = _site(ctx, site_id)
    acc.need(a, scope.ENTRY_ENTER, site["id"], "enter daily labour")
    day = parse_day(day)
    behalf = a.can(scope.ENTRY_ON_BEHALF, site["id"])
    who = ctx.id
    if engineer_id not in (None, "", ctx.id):
        if not behalf:
            raise Forbidden("Only the project manager or QS can open someone else's entries")
        who = inputs.ident(engineer_id, "a site engineer")
        if who not in ctx.members or acc.for_member(ctx, who).project_roles.get(site["id"]) != scope.SITE_ENGINEER:
            raise RuleError("Choose a site engineer of this project")
    row = day_row(ctx, site["id"], day)
    orders = [w for w in active_work_orders(ctx, site["id"], day) if who in w["engineers"]]
    for w in orders:
        e = row and db.row(ctx.conn, "SELECT * FROM lb_attendance_entries WHERE day_id=? AND wo_id=? AND engineer_id=?", (row["id"], w["id"], who))
        w["entry"] = entry_out(ctx, e) if e else None
        prev = db.row(ctx.conn, """SELECT e.id, d.day FROM lb_attendance_entries e JOIN lb_attendance_days d ON d.id=e.day_id
                                   WHERE e.wo_id=? AND e.engineer_id=? AND d.day<? AND e.no_labour=0 ORDER BY d.day DESC LIMIT 1""", (w["id"], who, day.isoformat()))
        w["previous"] = {"day": prev["day"], "lines": lines_of(ctx, prev["id"])} if prev else None
        w["assigned"] = who in w["engineers"]
        w["engineer_count"] = len(w.pop("engineers"))
        w.pop("start_date", None)
    prov = []
    if row:
        for e in db.rows(ctx.conn, "SELECT * FROM lb_attendance_entries WHERE day_id=? AND wo_id IS NULL AND engineer_id=? ORDER BY created_at", (row["id"], who)):
            o = entry_out(ctx, e)
            o["vendor"] = db.row(ctx.conn, "SELECT name FROM lb_vendors WHERE id=?", (e["vendor_id"],))["name"]
            o["work_head"] = db.row(ctx.conn, "SELECT n.name FROM lb_work_heads h JOIN lb_work_head_names n ON n.id=h.name_id WHERE h.id=?", (e["work_head_id"],))["name"]
            prov.append(o)
    back = int(masters.setting(ctx, ctx.company_id, "backdate_days"))
    out = {"project": {"id": site["id"], "code": site["code"], "name": site["name"]}, "engineer": {"id": who, "name": _name(ctx, who)},
           "on_behalf": who != ctx.id, "today": core.today().isoformat(), "earliest_day": (core.today() - dt.timedelta(days=back)).isoformat(),
           "entry_due": masters.setting(ctx, ctx.company_id, "dlr_entry_due"),
           "work_orders": orders, "provisional": prov,
           "categories": db.rows(ctx.conn, "SELECT id, name FROM lb_labour_categories WHERE company_id=? AND active=1 ORDER BY sort_order, lower(name)", (ctx.company_id,)),
           "work_heads": db.rows(ctx.conn, """SELECT h.id, n.name FROM lb_work_heads h JOIN lb_work_head_names n ON n.id=h.name_id
                                              WHERE h.site_id=? AND h.status='active' ORDER BY lower(n.name)""", (site["id"],)),
           "can_fill_on_behalf": behalf}
    out.update(day_summary(ctx, site["id"], day))
    out["revisions"] = _revisions_of(ctx, row["id"], who) if row else []
    return out


def _revisions_of(ctx: Ctx, day_id: str, engineer: str) -> list[dict]:
    """What became of the revisions raised on this engineer's entries: he does not open the DLR, so he reads it here."""
    import json
    rows = db.rows(ctx.conn, """SELECT r.*, v.name vendor FROM lb_attendance_revisions r JOIN lb_attendance_entries e ON e.id=r.entry_id JOIN lb_vendors v ON v.id=e.vendor_id
                                WHERE r.day_id=? AND e.engineer_id=? ORDER BY r.entered_at""", (day_id, engineer))
    return [{"id": r["id"], "revision_no": r["revision_no"], "status": r["status"], "reason": r["reason"], "vendor": r["vendor"], "entered_by_name": _name(ctx, r["entered_by"]),
             "entered_at": r["entered_at"], "decider_name": _name(ctx, r["decider_id"]), "decided_by_name": _name(ctx, r["decided_by"]), "decided_at": r["decided_at"],
             "decision_remarks": r["decision_remarks"], "after": json.loads(r["after"] or "{}")} for r in rows]


# ------------------------------------------------------------------ the status board (PM and QS)
def board(ctx: Ctx, site_id, day) -> dict:
    """Who has filled what for a day: one row per Site Engineer, with the work orders nobody is assigned to."""
    a = acc.load(ctx)
    site = _site(ctx, site_id)
    acc.need(a, scope.DLR_VIEW, site["id"], "see the daily labour status")
    day = parse_day(day)
    rows, orders, entries = engineer_rows(ctx, site["id"], day)
    out = {"project": {"id": site["id"], "code": site["code"], "name": site["name"]}, "engineers": rows,
           "unassigned": [{"wo_id": w["id"], "number": w["number"], "vendor": w["vendor"], "work_head": w["work_head"]} for w in orders if not w["engineers"]],
           "provisional": len([e for e in entries if not e["wo_id"]]),
           "can_act": a.can(scope.ENTRY_ON_BEHALF, site["id"]), "today": core.today().isoformat()}
    out.update(day_summary(ctx, site["id"], day))
    return out


def engineer_rows(ctx, site_id: str, day: dt.date) -> tuple[list[dict], list[dict], list[dict]]:
    """(one row per Site Engineer of the project, the work orders of that date, the day's entries). No access check:
    the board, the DLR and the reminders all read it. `ctx` needs only conn, company_id and members."""
    site = {"id": site_id}
    row = day_row(ctx, site["id"], day)
    orders = active_work_orders(ctx, site["id"], day)
    entries = db.rows(ctx.conn, "SELECT * FROM lb_attendance_entries WHERE day_id=?", (row["id"],)) if row else []
    done = {(e["wo_id"], e["engineer_id"]): e for e in entries if e["wo_id"]}
    absent = {r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_engineer_absences WHERE site_id=? AND day=?", (site["id"], day.isoformat()))}
    people = [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_project_members WHERE site_id=? AND role='site_engineer' AND active=1", (site["id"],))
              if r["member_id"] in ctx.members and ctx.members[r["member_id"]].active]
    rows = []
    for m in sorted(people, key=lambda x: ctx.members[x].name.lower()):
        mine = [w for w in orders if m in w["engineers"]]
        filled = [w for w in mine if (w["id"], m) in done]
        saved = [done[(w["id"], m)]["updated_at"] for w in filled]
        rows.append({"member_id": m, "name": ctx.members[m].name, "assigned": len(mine), "filled": len(filled), "done": bool(mine) and len(filled) == len(mine),
                     "pending": [{"wo_id": w["id"], "number": w["number"], "vendor": w["vendor"]} for w in mine if (w["id"], m) not in done],
                     "last_saved": max(saved) if saved else None, "absent": m in absent, "confirmer_name": _name(ctx, _confirmer_or_none(ctx, m))})
    return rows, orders, entries


def _confirmer_or_none(ctx: Ctx, member_id: str):
    try:
        return confirmer_for(ctx, member_id)
    except RuleError:
        return None


def _engineer_on(ctx: Ctx, site_id: str, member_id) -> str:
    if not isinstance(member_id, str) or acc.for_member(ctx, member_id).project_roles.get(site_id) != scope.SITE_ENGINEER:
        raise RuleError("Choose a site engineer of this project")
    return member_id


def remind(ctx: Ctx, site_id, day, data: dict) -> dict:
    """Sends an engineer a notification listing the vendors he has not filled yet."""
    b = board(ctx, site_id, day)
    acc.need(acc.load(ctx), scope.ENTRY_ON_BEHALF, b["project"]["id"], "send reminders")
    m = _engineer_on(ctx, b["project"]["id"], data.get("member_id"))
    row = next((r for r in b["engineers"] if r["member_id"] == m), None)
    if not row or not row["pending"]:
        raise RuleError("%s has nothing pending for this date" % ctx.members[m].name)
    core.notify(ctx.conn, [m], "Labour count pending for %s on %s: %s" % (b["project"]["code"], b["day"], ", ".join(p["vendor"] for p in row["pending"])),
                "#/labour/entry/%s/%s" % (b["project"]["id"], b["day"]), skip=ctx.id)
    return {"reminded": row["name"], "pending": len(row["pending"])}


def mark_absent(ctx: Ctx, site_id, day, data: dict) -> dict:
    """Records that an engineer is away for the day, and tells the QS (or, with no QS, the PM) to fill his vendors."""
    a = acc.load(ctx)
    site = _site(ctx, site_id)
    acc.need(a, scope.ENTRY_ON_BEHALF, site["id"], "mark an engineer absent")
    d = parse_day(day)
    m = _engineer_on(ctx, site["id"], data.get("member_id"))
    on = inputs.flag(data.get("absent", True))
    if team.project_status(site) == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    row = day_row(ctx, site["id"], d)
    if on:
        ds.check_date(d, core.today(), int(masters.setting(ctx, ctx.company_id, "backdate_days")), row is not None)
        if row and row["status"] != ds.OPEN:
            raise RuleError("This day is %s, so nobody is marked absent on it" % ("approved and locked" if row["status"] == ds.APPROVED else "a no-work day"))
    have = db.row(ctx.conn, "SELECT id FROM lb_engineer_absences WHERE site_id=? AND day=? AND member_id=?", (site["id"], d.isoformat(), m))
    if on and not have:
        ctx.conn.execute("INSERT INTO lb_engineer_absences(id, site_id, day, member_id, marked_by, marked_at) VALUES (?,?,?,?,?,?)", (db.new_id(), site["id"], d.isoformat(), m, ctx.id, core.now()))
        team_rows = db.rows(ctx.conn, "SELECT member_id, role FROM lb_project_members WHERE site_id=? AND active=1 AND role IN ('qs', 'pm')", (site["id"],))
        qs = [r["member_id"] for r in team_rows if r["role"] == "qs"] or [r["member_id"] for r in team_rows if r["role"] == "pm"]      # decision D9
        core.notify(ctx.conn, qs, "%s is absent on %s: please fill the labour count for his vendors on %s" % (ctx.members[m].name, d.isoformat(), site["code"]),
                    "#/labour/board/%s/%s" % (site["id"], d.isoformat()), skip=ctx.id)
    elif not on and have:
        ctx.conn.execute("DELETE FROM lb_engineer_absences WHERE id=?", (have["id"],))
    if on != bool(have):
        core.emit(ctx, "labour.engineer.absent" if on else "labour.engineer.present", "member", m, ctx.id, ctx.company_id, site_id=site["id"], day=d.isoformat())
    return board(ctx, site["id"], d.isoformat())
