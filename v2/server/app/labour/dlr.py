"""The Daily Labour Report: confirming a day's entries, locking the day, revising it afterwards, and
the report itself. Nobody types a DLR: it is read from the entries (attendance.py).

Who confirms (decisions A1.3 and A1.3a): each entry is confirmed by the boss of the Site Engineer it
belongs to, or by anyone further up that engineer's reporting line. When two engineers report to
different bosses, each boss confirms only his own engineers' entries. The day is approved, and
locked, when every entry is confirmed and no assigned vendor is left without an entry.

After that a day is changed only by a revision (R1, then R2, then closed for good): entered with a
reason by the engineer, the PM or the QS, and applied only when the engineer's boss approves it.
The rules are in rules/dlr_state.py.
"""
from __future__ import annotations

import datetime as dt
import json

from .. import core, db
from ..core import Ctx, Forbidden, NotFound
from ..domain.hierarchy import chain_above
from ..domain.model import RuleError
from . import access as acc
from . import attendance as att
from . import inputs, team
from .rules import dlr_state as ds
from .rules import mandays, scope


# ------------------------------------------------------------------ who stands where
def above(ctx: Ctx, engineer_id: str) -> list[str]:
    """Everyone up this engineer's reporting line, nearest first. Empty when the line is broken."""
    try:
        return [m.id for m in chain_above(engineer_id, ctx.members)]
    except RuleError:
        return []


def _can_confirm(ctx: Ctx, engineer_id: str) -> bool:
    return ctx.id in above(ctx, engineer_id)


def _is_confirmer(ctx: Ctx, engineer_id: str) -> bool:
    """True for the engineer's own boss: the nearest active person above him."""
    return above(ctx, engineer_id)[:1] == [ctx.id]


def _entries(ctx: Ctx, day_id: str) -> list[dict]:
    return db.rows(ctx.conn, "SELECT * FROM lb_attendance_entries WHERE day_id=? ORDER BY created_at", (day_id,))


def _may_view(ctx: Ctx, a: scope.Access, site_id: str, entries: list[dict], what: str = "see the daily labour report") -> None:
    """The DLR is open to the roles of the register, and to whoever confirms one of its entries."""
    if a.any and a.sees_project(site_id) and a.can(scope.DLR_VIEW, site_id):
        return
    if any(_can_confirm(ctx, e["engineer_id"]) for e in entries):
        return
    acc.need(a, scope.DLR_VIEW, site_id, what)


def _missing(ctx: Ctx, site_id: str, day: dt.date, entries: list[dict]) -> list[dict]:
    """Assigned vendors with no entry: (work order, engineer) pairs still to be filled for this date."""
    orders = {w["id"]: w for w in att.active_work_orders(ctx, site_id, day)}
    pairs = [(w["id"], m) for w in orders.values() for m in w["engineers"]]
    gaps = ds.missing(pairs, [(e["wo_id"], e["engineer_id"]) for e in entries if e["wo_id"]])
    return [{"wo_id": w, "number": orders[w]["number"], "vendor": orders[w]["vendor"], "engineer_id": m, "engineer_name": att._name(ctx, m)} for w, m in gaps]


# ------------------------------------------------------------------ returning an entry
def returned_note(ctx: Ctx, entry_id: str) -> str | None:
    """The comment an entry was returned with, while it is still to be corrected. Read from the history, so no new column."""
    t = db.row(ctx.conn, "SELECT action, remarks FROM timeline WHERE entity_type='lb_entry' AND entity_id=? ORDER BY id DESC LIMIT 1", (entry_id,))
    return t["remarks"] if t and t["action"] == "Returned" else None


def return_entry(ctx: Ctx, entry_id, data: dict) -> dict:
    """Sends an entry of an open day back to the site engineer with what is wrong."""
    e = _entry_with_day(ctx, entry_id)
    a = acc.load(ctx)
    entries = _entries(ctx, e["day_id"])
    _may_view(ctx, a, e["site_id"], entries, "return a daily labour entry")
    if team.project_status(att._site(ctx, e["site_id"])) == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    if not _can_confirm(ctx, e["engineer_id"]):
        raise Forbidden("Only the site engineer's own manager, or someone above, can return this entry")
    if e["day_status"] != ds.OPEN:
        raise RuleError("This day is approved and locked. A change now needs a revision.")
    if e["confirmed_at"]:
        raise RuleError("Take back the confirmation before returning this entry")
    note = inputs.text(data.get("remarks"), "What should be corrected", 500, required=True)
    core.log(ctx.conn, "lb_entry", e["id"], ctx.id, "Returned", note)
    core.log(ctx.conn, "lb_day", e["day_id"], ctx.id, "Entry of %s returned" % att._name(ctx, e["engineer_id"]), note)
    core.emit(ctx, "labour.entry.returned", "lb_entry", e["id"], ctx.id, ctx.company_id, site_id=e["site_id"], day=e["day"], remarks=note)
    core.notify(ctx.conn, [e["engineer_id"]], "Your labour count for %s was returned: %s" % (e["day"], note[:120]),
                "#/labour/entry/%s/%s" % (e["site_id"], e["day"]), skip=ctx.id)
    return day_view(ctx, e["site_id"], e["day"])


# ------------------------------------------------------------------ confirming and locking
def confirm(ctx: Ctx, site_id, day, data: dict | None = None) -> dict:
    """Confirms the entries of this person's own engineers. The day locks when every entry is confirmed.

    Someone further up the line confirms other bosses' entries only by asking to (`take_over`), and that boss is told."""
    take_over = inputs.flag((data or {}).get("take_over")) if isinstance(data, dict) else False
    a = acc.load(ctx)
    site = att._site(ctx, site_id)
    d = att.parse_day(day)
    row = att.day_row(ctx, site["id"], d)
    entries = _entries(ctx, row["id"]) if row else []
    _may_view(ctx, a, site["id"], entries, "confirm the daily labour report")
    if team.project_status(site) == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    if not row or row["status"] == ds.NO_WORK or not entries:
        raise RuleError("Nothing has been entered for this date, so there is nothing to confirm")
    if row["status"] == ds.APPROVED:
        raise RuleError("This day is already approved")
    mine_to = _can_confirm if take_over else _is_confirmer
    mine = [e for e in entries if not e["confirmed_at"] and mine_to(ctx, e["engineer_id"])]
    if not mine:
        raise Forbidden("No entry of this day is waiting for you. Each entry is confirmed by the site engineer's own manager.")
    gaps = _missing(ctx, site["id"], d, entries)
    my_gaps = [g for g in gaps if mine_to(ctx, g["engineer_id"])]
    if my_gaps:
        raise RuleError("Not filled yet: %s. Every vendor needs a count or a \"No labour today\" mark before the day is confirmed."
                        % "; ".join("%s (%s)" % (g["vendor"], g["engineer_name"]) for g in my_gaps[:8]))
    if any(returned_note(ctx, e["id"]) for e in mine):
        raise RuleError("An entry you returned has not been corrected yet. Edit it yourself or wait for the site engineer.")
    note = inputs.text((data or {}).get("remarks") if isinstance(data, dict) else None, "Comment", 500)
    now = core.now()
    for e in mine:
        ctx.conn.execute("UPDATE lb_attendance_entries SET confirmed_by=?, confirmed_at=? WHERE id=?", (ctx.id, now, e["id"]))
    if note:
        core.log(ctx.conn, "lb_day", row["id"], ctx.id, "Comment on confirmation", note)
    core.emit(ctx, "labour.entries.confirmed", "lb_day", row["id"], ctx.id, ctx.company_id, site_id=site["id"], day=d.isoformat(), entries=[e["id"] for e in mine], take_over=take_over, remarks=note)
    stepped_over = {above(ctx, e["engineer_id"])[0] for e in mine if not _is_confirmer(ctx, e["engineer_id"])}
    core.notify(ctx.conn, stepped_over, "%s confirmed the labour entries of your site engineers for %s on %s" % (ctx.me.name, site["code"], d.isoformat()),
                "#/labour/dlr/%s/%s" % (site["id"], d.isoformat()), skip=ctx.id)
    left = [e for e in entries if not e["confirmed_at"] and e not in mine]
    if not left and not gaps:
        ctx.conn.execute("UPDATE lb_attendance_days SET status='approved', approved_at=?, updated_at=? WHERE id=?", (now, now, row["id"]))
        core.log(ctx.conn, "lb_day", row["id"], ctx.id, "Daily labour report approved", "%s, %s" % (site["code"], d.isoformat()))
        core.emit(ctx, "labour.day.approved", "lb_day", row["id"], ctx.id, ctx.company_id, site_id=site["id"], day=d.isoformat())
    else:
        waiting = {att.confirmer_for(ctx, e["engineer_id"]) for e in left if above(ctx, e["engineer_id"])}
        core.notify(ctx.conn, waiting, "Labour entries for %s on %s are waiting for your confirmation" % (site["code"], d.isoformat()),
                    "#/labour/dlr/%s/%s" % (site["id"], d.isoformat()), skip=ctx.id)
    return day_view(ctx, site["id"], d.isoformat())


def unconfirm(ctx: Ctx, site_id, day) -> dict:
    """Takes back this person's confirmation while the day is still open, so the entries can be corrected."""
    a = acc.load(ctx)
    site = att._site(ctx, site_id)
    d = att.parse_day(day)
    row = att.day_row(ctx, site["id"], d)
    entries = _entries(ctx, row["id"]) if row else []
    _may_view(ctx, a, site["id"], entries)
    if row and row["status"] == ds.APPROVED:
        raise RuleError("This day is approved and locked. A change now needs a revision.")
    mine = [e for e in entries if e["confirmed_at"] and e["confirmed_by"] == ctx.id]
    if not mine:
        raise RuleError("There is no confirmation of yours to take back on this date")
    for e in mine:
        ctx.conn.execute("UPDATE lb_attendance_entries SET confirmed_by=NULL, confirmed_at=NULL WHERE id=?", (e["id"],))
    core.emit(ctx, "labour.entries.unconfirmed", "lb_day", row["id"], ctx.id, ctx.company_id, site_id=site["id"], day=d.isoformat(), entries=[e["id"] for e in mine])
    return day_view(ctx, site["id"], d.isoformat())


# ------------------------------------------------------------------ revisions (R1, R2)
def _entry_with_day(ctx: Ctx, entry_id) -> dict:
    e = db.row(ctx.conn, """SELECT e.*, d.site_id, d.day, d.status day_status, d.revision_no, d.locked_by_list_id
                            FROM lb_attendance_entries e JOIN lb_attendance_days d ON d.id=e.day_id WHERE e.id=? AND e.company_id=?""",
               (entry_id if isinstance(entry_id, str) else "", ctx.company_id))
    if not e:
        raise NotFound("Entry not found")
    return e


def _snapshot(ctx: Ctx, e: dict) -> dict:
    return {"lines": att.lines_of(ctx, e["id"]), "no_labour": bool(e["no_labour"]), "activity_note": e["activity_note"], "nmr_purpose": e["nmr_purpose"]}


def _pending(ctx: Ctx, day_id: str) -> dict | None:
    return db.row(ctx.conn, "SELECT * FROM lb_attendance_revisions WHERE day_id=? AND status='pending'", (day_id,))


def request_revision(ctx: Ctx, data: dict) -> dict:
    """Enters a change to one entry of an approved day, with a reason. Nothing changes until it is approved."""
    e = _entry_with_day(ctx, data.get("entry_id"))
    a = acc.load(ctx)
    acc.need(a, scope.ENTRY_ENTER, e["site_id"], "revise daily labour")
    if e["engineer_id"] != ctx.id and not a.can(scope.ENTRY_ON_BEHALF, e["site_id"]):
        raise Forbidden("This entry belongs to another site engineer")
    if team.project_status(att._site(ctx, e["site_id"])) == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    if e["locked_by_bill_id"] and e["day_status"] == ds.APPROVED:
        raise RuleError("This entry is inside an approved RA bill, so it can no longer be revised. Correct it in the next bill.")
    ds.check_can_revise(e["day_status"], e["revision_no"], _pending(ctx, e["day_id"]) is not None, bool(e["locked_by_list_id"] or e["locked_by_bill_id"]))
    reason = inputs.text(data.get("reason"), "Reason for the revision", 300, required=True)
    no_labour = inputs.flag(data.get("no_labour"))
    nmr_ok, ot_ok = att.allowed_categories(ctx, e["wo_id"])
    lines = [] if no_labour else att._clean_lines(ctx, data.get("lines"), nmr_ok, ot_ok, has_order=bool(e["wo_id"]))
    if not no_labour and not lines:
        raise RuleError('Enter at least one worker, or mark "No labour today"')
    note = inputs.text(data["activity_note"] if "activity_note" in data else e["activity_note"], "Work location / activity", 300)
    shared = e["wo_id"] and db.row(ctx.conn, "SELECT COUNT(*) n FROM lb_wo_engineers WHERE wo_id=? AND removed_at IS NULL", (e["wo_id"],))["n"] > 1
    if shared and not no_labour and not note:
        raise RuleError("Work location / activity is required: more than one engineer enters for this vendor")
    any_nmr = any(ln["nmr_full"] or ln["nmr_half"] or ln["nmr_ot_hours"] > 0 for ln in lines)
    purpose = inputs.text(data.get("nmr_purpose"), "What the daily-wage workers were used for", 300) if any_nmr else None
    if any_nmr and not purpose:
        raise RuleError("Say what the daily-wage workers were used for")
    names = {c["id"]: c["name"] for c in db.rows(ctx.conn, "SELECT id, name FROM lb_labour_categories WHERE company_id=?", (ctx.company_id,))}
    after = {"lines": [{"labour_category_id": ln["labour_category_id"], "name": names[ln["labour_category_id"]], "prw_full": ln["prw_full"], "prw_half": ln["prw_half"],
                        "nmr_full": ln["nmr_full"], "nmr_half": ln["nmr_half"], "nmr_ot_hours": float(ln["nmr_ot_hours"])} for ln in lines],
             "no_labour": no_labour, "activity_note": note, "nmr_purpose": purpose}
    before = _snapshot(ctx, e)
    if _same(before, after):
        raise RuleError("Nothing is changed in this revision")
    decider = att.confirmer_for(ctx, e["engineer_id"])
    rid = db.new_id()
    ctx.conn.execute("""INSERT INTO lb_attendance_revisions(id, day_id, revision_no, reason, status, entered_by, entered_at, decider_id, entry_id, before, after)
                        VALUES (?,?,?,?,'pending',?,?,?,?,?,?)""",
                     (rid, e["day_id"], e["revision_no"] + 1, reason, ctx.id, core.now(), decider, e["id"], json.dumps(before), json.dumps(after)))
    site = att._site(ctx, e["site_id"])
    core.emit(ctx, "labour.revision.entered", "lb_day", e["day_id"], ctx.id, ctx.company_id, site_id=e["site_id"], day=e["day"], revision=rid, reason=reason, old=before, new=after)
    core.notify(ctx.conn, [decider], "A revision of the labour report for %s on %s is waiting for your approval" % (site["code"], e["day"]),
                "#/labour/dlr/%s/%s" % (e["site_id"], e["day"]), skip=None)
    return {"id": rid, "revision_no": e["revision_no"] + 1, "status": "pending", "decider_name": att._name(ctx, decider)}


def _key(side: dict) -> tuple:
    lines = sorted((ln["labour_category_id"], int(ln["prw_full"]), int(ln["prw_half"]), int(ln["nmr_full"]), int(ln["nmr_half"]), float(ln["nmr_ot_hours"])) for ln in side["lines"])
    return (tuple(lines), bool(side["no_labour"]), side["activity_note"] or None, side["nmr_purpose"] or None)


def _same(a: dict, b: dict) -> bool:
    return _key(a) == _key(b)


def decide_revision(ctx: Ctx, revision_id, approve: bool, remarks=None) -> dict:
    """Approves a pending revision (the new figures take effect and the day becomes R1 or R2), or returns it."""
    acc.load(ctx)
    r = db.row(ctx.conn, """SELECT r.*, d.site_id, d.day, d.status day_status, d.revision_no day_revision, d.company_id FROM lb_attendance_revisions r
                            JOIN lb_attendance_days d ON d.id=r.day_id WHERE r.id=? AND d.company_id=?""", (revision_id if isinstance(revision_id, str) else "", ctx.company_id))
    if not r:
        raise NotFound("Revision not found")
    e = _entry_with_day(ctx, r["entry_id"])
    if not _can_confirm(ctx, e["engineer_id"]):
        a = acc.load(ctx)
        if not (a.any and a.sees_project(r["site_id"])):
            raise NotFound("Revision not found")                 # someone outside the project learns nothing about it
        raise Forbidden("This revision is decided by %s" % (att._name(ctx, r["decider_id"]) or "the site engineer's manager"))
    if team.project_status(att._site(ctx, r["site_id"])) == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    if r["status"] != "pending":
        raise RuleError("This revision has already been decided")
    remarks = inputs.text(remarks, "A comment saying why it is returned" if not approve else "Remarks", 300, required=not approve)
    now = core.now()
    if approve:
        if e["locked_by_bill_id"]:
            raise RuleError("This entry is inside an approved RA bill, so it can no longer be revised. Correct it in the next bill.")
        if e["locked_by_list_id"]:
            raise RuleError("This day is inside an approved weekly payment list. Correct it with an adjustment in next week's list.")
        after = json.loads(r["after"])
        ctx.conn.execute("UPDATE lb_attendance_entries SET activity_note=?, nmr_purpose=?, no_labour=?, updated_at=? WHERE id=?",
                         (after.get("activity_note"), after.get("nmr_purpose"), 1 if after.get("no_labour") else 0, now, e["id"]))
        att._write(ctx, e["id"], [dict(ln, nmr_ot_hours=inputs.Decimal(str(ln.get("nmr_ot_hours") or 0))) for ln in after.get("lines", [])])
        ctx.conn.execute("UPDATE lb_attendance_days SET revision_no=?, updated_at=? WHERE id=?", (r["revision_no"], now, r["day_id"]))
        core.log(ctx.conn, "lb_day", r["day_id"], ctx.id, "Labour report revised (R%d)" % r["revision_no"], r["reason"])
    ctx.conn.execute("UPDATE lb_attendance_revisions SET status=?, decided_by=?, decided_at=?, decision_remarks=? WHERE id=?",
                     ("approved" if approve else "returned", ctx.id, now, remarks, r["id"]))
    core.emit(ctx, "labour.revision.approved" if approve else "labour.revision.returned", "lb_day", r["day_id"], ctx.id, ctx.company_id,
              site_id=r["site_id"], day=r["day"], revision=r["id"], revision_no=r["revision_no"], remarks=remarks)
    site = att._site(ctx, r["site_id"])
    reads_dlr = acc.for_member(ctx, r["entered_by"]).can(scope.DLR_VIEW, r["site_id"])          # a Site Engineer reads the outcome on his entry screen
    core.notify(ctx.conn, [r["entered_by"]], "Your revision of the labour report for %s on %s was %s" % (site["code"], r["day"], "approved" if approve else "returned: " + remarks),
                "#/labour/%s/%s/%s" % ("dlr" if reads_dlr else "entry", r["site_id"], r["day"]), skip=ctx.id)
    if approve and e["engineer_id"] != r["entered_by"]:            # someone else changed this engineer's entry: he is told too
        core.notify(ctx.conn, [e["engineer_id"]], "Your labour entry for %s on %s was revised by %s and the change is approved" % (site["code"], inputs.nice_date(r["day"]), att._name(ctx, r["entered_by"]) or "your manager"),
                    "#/labour/entry/%s/%s" % (r["site_id"], r["day"]), skip=ctx.id)
    if not _is_confirmer(ctx, e["engineer_id"]):
        core.notify(ctx.conn, above(ctx, e["engineer_id"])[:1], "%s %s a revision of the labour report for %s on %s" % (ctx.me.name, "approved" if approve else "returned", site["code"], r["day"]),
                    "#/labour/dlr/%s/%s" % (r["site_id"], r["day"]), skip=ctx.id)
    return day_view(ctx, r["site_id"], r["day"])


# ------------------------------------------------------------------ the report
def _cells(lines: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for ln in lines:
        c = out.setdefault(ln["labour_category_id"], {"prw": 0.0, "nmr": 0.0, "ot_hours": 0.0})
        t = mandays.line_totals(ln)
        c["prw"] += float(t["prw"]); c["nmr"] += float(t["nmr"]); c["ot_hours"] += float(t["ot_hours"])
    return out


def _sum(lines: list[dict]) -> dict:
    t = mandays.totals(lines)
    return {"man_days_prw": float(t["prw"]), "man_days_nmr": float(t["nmr"]), "man_days": float(t["total"]), "ot_hours": float(t["ot_hours"]), "headcount": t["headcount"]}


def report(ctx: Ctx, site: dict, d: dt.date) -> dict:
    """One day's DLR for a project, read from its entries. No access check: day_view, the PDF and the register call it."""
    row = att.day_row(ctx, site["id"], d)
    entries = _entries(ctx, row["id"]) if row else []
    outs = {e["id"]: att.entry_out(ctx, e) for e in entries}
    info = {}
    for w in db.rows(ctx.conn, """SELECT w.id, w.number, r.expected_strength FROM lb_work_orders w LEFT JOIN lb_wo_revisions r ON r.id=w.current_revision_id WHERE w.site_id=?""", (site["id"],)):
        info[w["id"]] = w
    vendor = {v["id"]: v["name"] for v in db.rows(ctx.conn, "SELECT id, name FROM lb_vendors WHERE company_id=?", (ctx.company_id,))}
    heads = {x["id"]: x["name"] for x in db.rows(ctx.conn, "SELECT h.id, n.name FROM lb_work_heads h JOIN lb_work_head_names n ON n.id=h.name_id WHERE h.site_id=?", (site["id"],))}
    groups: dict[tuple, dict] = {}
    for e in entries:
        key = (e["wo_id"] or "", e["vendor_id"], e["work_head_id"])
        g = groups.setdefault(key, {"wo_id": e["wo_id"], "number": info[e["wo_id"]]["number"] if e["wo_id"] in info else None, "vendor_id": e["vendor_id"],
                                    "vendor": vendor.get(e["vendor_id"], ""), "work_head": heads.get(e["work_head_id"], ""), "provisional": not e["wo_id"],
                                    "expected_strength": info[e["wo_id"]]["expected_strength"] if e["wo_id"] in info else None, "entries": [], "_lines": []})
        g["entries"].append(outs[e["id"]])
        g["_lines"] += outs[e["id"]]["lines"]
    rows, all_lines, used = [], [], set()
    for g in sorted(groups.values(), key=lambda x: (x["provisional"], x["vendor"].lower(), x["work_head"].lower())):
        lines = g.pop("_lines")
        g.update(_sum(lines))
        g["cells"] = _cells(lines)
        exp = g["expected_strength"]
        g["shortfall"] = max(0, exp - g["headcount"]) if exp is not None and not g["provisional"] else 0
        g["notes"] = [n for n in dict.fromkeys(x["activity_note"] for x in g["entries"] if x["activity_note"])]
        nmr_ok, ot_ok = att.allowed_categories(ctx, g["wo_id"])
        g["nmr_categories"], g["ot_categories"] = sorted(nmr_ok), sorted(ot_ok)
        used |= set(g["cells"])
        all_lines += lines
        rows.append(g)
    cats = [c for c in db.rows(ctx.conn, "SELECT id, name FROM lb_labour_categories WHERE company_id=? ORDER BY sort_order, lower(name)", (ctx.company_id,)) if c["id"] in used]
    totals = _sum(all_lines)
    totals["cells"] = _cells(all_lines)
    revs = []
    for r in (db.rows(ctx.conn, "SELECT * FROM lb_attendance_revisions WHERE day_id=? ORDER BY entered_at", (row["id"],)) if row else []):
        o = outs.get(r["entry_id"])
        eng = next((e["engineer_id"] for e in entries if e["id"] == r["entry_id"]), None)
        revs.append({"id": r["id"], "revision_no": r["revision_no"], "status": r["status"], "reason": r["reason"], "entered_by_name": att._name(ctx, r["entered_by"]), "entered_at": r["entered_at"],
                     "decider_name": att._name(ctx, r["decider_id"]), "decided_by_name": att._name(ctx, r["decided_by"]), "decided_at": r["decided_at"], "decision_remarks": r["decision_remarks"],
                     "vendor": vendor.get(o["vendor_id"], "") if o else "", "engineer_name": o["engineer_name"] if o else None,
                     "before": json.loads(r["before"] or "{}"), "after": json.loads(r["after"] or "{}"),
                     "can_decide": r["status"] == "pending" and eng is not None and _can_confirm(ctx, eng)})
    out = {"project": {"id": site["id"], "code": site["code"], "name": site["name"]}, "categories": cats,
           "rows": [g for g in rows if not g["provisional"]], "provisional_rows": [g for g in rows if g["provisional"]], "totals": totals,
           "entered_by": sorted({o["entered_by_name"] for o in outs.values() if o["entered_by_name"]}),
           "confirmed_by": sorted({o["confirmed_by_name"] for o in outs.values() if o["confirmed_by_name"]}),
           "approved_at": row["approved_at"] if row else None, "revisions": revs, "missing": _missing(ctx, site["id"], d, entries) if not row or row["status"] == ds.OPEN else [],
           "today": core.today().isoformat()}
    out.update(att.day_summary(ctx, site["id"], d))
    return out


def day_view(ctx: Ctx, site_id, day) -> dict:
    """The DLR on screen, with what this person may do to it."""
    a = acc.load(ctx)
    site = att._site(ctx, site_id)
    d = att.parse_day(day)
    row = att.day_row(ctx, site["id"], d)
    entries = _entries(ctx, row["id"]) if row else []
    _may_view(ctx, a, site["id"], entries)
    out = report(ctx, site, d)
    open_day = bool(row) and row["status"] == ds.OPEN
    mine = [e for e in entries if _is_confirmer(ctx, e["engineer_id"])]
    others = [e for e in entries if _can_confirm(ctx, e["engineer_id"]) and not _is_confirmer(ctx, e["engineer_id"]) and not e["confirmed_at"]]
    my_gaps = [g for g in out["missing"] if _is_confirmer(ctx, g["engineer_id"])]
    on_behalf = a.any and a.can(scope.ENTRY_ON_BEHALF, site["id"])
    pending = bool(row) and _pending(ctx, row["id"]) is not None
    can_revise = bool(row) and row["status"] == ds.APPROVED and not pending and row["revision_no"] < ds.MAX_REVISIONS and not row["locked_by_list_id"]
    out["can"] = {"confirm": len([e for e in mine if not e["confirmed_at"]]) if open_day else 0,
                  "confirm_blocked": ("Not filled yet: " + "; ".join("%s (%s)" % (g["vendor"], g["engineer_name"]) for g in my_gaps[:8])) if my_gaps else None,
                  "take_over": len(others) if open_day else 0,
                  "take_over_for": sorted({att._name(ctx, above(ctx, e["engineer_id"])[0]) for e in others}) if open_day else [],
                  "take_over_blocked": bool([g for g in out["missing"] if _can_confirm(ctx, g["engineer_id"])]) if open_day else False,
                  "unconfirm": len([e for e in entries if e["confirmed_at"] and e["confirmed_by"] == ctx.id]) if open_day else 0,
                  "revise": can_revise and on_behalf, "fill": on_behalf and open_day, "documents": a.any and a.can(scope.DLR_VIEW, site["id"])}
    out["comments"] = [{"at": t["at"], "actor": att._name(ctx, t["actor_id"]), "action": t["action"], "remarks": t["remarks"]}
                       for t in (db.rows(ctx.conn, "SELECT at, actor_id, action, remarks FROM timeline WHERE entity_type='lb_day' AND entity_id=? AND remarks IS NOT NULL ORDER BY id", (row["id"],)) if row else [])
                       if t["action"] != "Daily labour report approved"]
    for g in out["rows"] + out["provisional_rows"]:
        for o in g["entries"]:
            waiting_one = open_day and not o["confirmed"]
            o["returned_note"] = returned_note(ctx, o["id"]) if waiting_one else None
            o["can_return"] = waiting_one and _can_confirm(ctx, o["engineer_id"])
            o["can_edit"] = waiting_one and on_behalf and not g["provisional"]
            o["can_revise"] = out["can"]["revise"] and not next(e for e in entries if e["id"] == o["id"])["locked_by_bill_id"]
    return out


# ------------------------------------------------------------------ what is waiting on this person
def waiting(ctx: Ctx) -> dict:
    """Open days with entries this person confirms, and revisions this person decides."""
    acc.require_installed(ctx.conn)
    days: dict[tuple, dict] = {}
    for e in db.rows(ctx.conn, """SELECT e.engineer_id, d.site_id, d.day, s.code, s.name FROM lb_attendance_entries e JOIN lb_attendance_days d ON d.id=e.day_id
                                  JOIN sites s ON s.id=d.site_id WHERE e.company_id=? AND d.status='open' AND e.confirmed_at IS NULL ORDER BY d.day""", (ctx.company_id,)):
        if _can_confirm(ctx, e["engineer_id"]) and att.confirmer_for(ctx, e["engineer_id"]) == ctx.id:
            x = days.setdefault((e["site_id"], e["day"]), {"site_id": e["site_id"], "code": e["code"], "name": e["name"], "day": e["day"], "entries": 0})
            x["entries"] += 1
    revs = [{"id": r["id"], "site_id": r["site_id"], "code": r["code"], "day": r["day"], "revision_no": r["revision_no"], "reason": r["reason"], "entered_by_name": att._name(ctx, r["entered_by"])}
            for r in db.rows(ctx.conn, """SELECT r.*, d.site_id, d.day, s.code FROM lb_attendance_revisions r JOIN lb_attendance_days d ON d.id=r.day_id JOIN sites s ON s.id=d.site_id
                                          WHERE d.company_id=? AND r.status='pending' AND r.decider_id=? ORDER BY r.entered_at""", (ctx.company_id, ctx.id))]
    return {"days": list(days.values()), "revisions": revs}


def waiting_count(ctx: Ctx) -> int:
    w = waiting(ctx)
    return len(w["days"]) + len(w["revisions"])
