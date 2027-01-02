"""Weekly payment lists and advances (requirements section 7).

A list is made for one project and one period, with a row for every active work order that has
approved attendance in the period. The QS or PM prepares it, the PM approves it, the Managing Partner
gives the final approval. On final approval every row with an amount becomes a type 1 advance on its
work order, and the days of the period are locked against further revision. An ad hoc (type 2)
advance is requested by the PM against a work order and decided by the Managing Partner.

Two things the requirements tie to later phases are done by hand until those are built:
  * "Paid" will come from the Tally import (section 9). Until then Accounts marks an advance paid.
  * Recovery happens in RA bills (section 8). Until then `recovered_amount` stays 0.

The arithmetic and the rules are in rules/payments.py. Nothing here is ever sent to a Site Engineer:
he has no payment right at all.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from .. import core, db
from ..core import Ctx, Forbidden, NotFound
from ..domain.model import RuleError
from . import access as acc
from . import attendance as att
from . import inputs, masters, team
from . import paylog
from .rules import mandays, scope
from .rules import payments as pr
from .rules import wo_state as ws

ZERO = Decimal(0)


# ------------------------------------------------------------------ loading
def _list(ctx: Ctx, list_id) -> dict:
    row = db.row(ctx.conn, "SELECT * FROM lb_payment_lists WHERE id=? AND company_id=?", (list_id if isinstance(list_id, str) else "", ctx.company_id))
    if not row:
        raise NotFound("Payment list not found")
    return row


def _open_site(ctx: Ctx, site_id: str) -> dict:
    site = att._site(ctx, site_id)
    if team.project_status(site) == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    return site


def _name(ctx: Ctx, member_id) -> str | None:
    m = ctx.members.get(member_id) if member_id else None
    return m.name if m else None


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


# ------------------------------------------------------------------ what a work order has been paid
def exposure(ctx: Ctx, wo_id: str, skip_list_id: str | None = None) -> dict:
    """Advances on one work order: paid, recovered, outstanding, and approved but not yet paid."""
    advanced = recovered = waiting = ZERO
    for a in db.rows(ctx.conn, "SELECT status, amount, paid_amount, recovered_amount, list_id FROM lb_advances WHERE wo_id=?", (wo_id,)):
        if a["status"] == pr.PAID:
            advanced += _d(a["paid_amount"])
            recovered += _d(a["recovered_amount"])
        elif a["status"] == pr.ADV_APPROVED and (skip_list_id is None or a["list_id"] != skip_list_id):
            waiting += _d(a["amount"])
    # money that went, or will go, to the vendor through RA bills (their net already leaves out the advances they recovered)
    billed = bills_due = ZERO
    last_bill = None
    for b in db.rows(ctx.conn, "SELECT net_payable, paid_amount, doc_date FROM lb_bills WHERE wo_id=? AND status='approved' ORDER BY doc_date", (wo_id,)):
        billed += _d(b["paid_amount"])
        bills_due += max(ZERO, _d(b["net_payable"]) - _d(b["paid_amount"]))
        last_bill = b["doc_date"]
    # security deposit given back (or approved to be given back) is money to the vendor too
    sd = db.row(ctx.conn, """SELECT COALESCE(SUM(CASE WHEN status='paid' THEN paid_amount ELSE 0 END), 0) p, COALESCE(SUM(CASE WHEN status='approved' THEN amount ELSE 0 END), 0) w
                             FROM lb_sd_releases WHERE wo_id=?""", (wo_id,))
    billed += _d(sd["p"])
    bills_due += _d(sd["w"])
    paid = advanced + billed
    return {"paid": paid, "recovered": recovered, "outstanding": advanced - recovered, "approved_unpaid": waiting, "committed": paid + waiting + bills_due, "last_bill": last_bill}


def _wo_facts(ctx: Ctx, wo_id: str) -> dict:
    return db.row(ctx.conn, """SELECT w.id, w.number, w.site_id, w.vendor_id, w.status, w.start_date, v.name vendor, v.code vendor_code, n.name work_head, r.value,
                                      r.expiry_date, r.weekly_advance_per_person FROM lb_work_orders w JOIN lb_vendors v ON v.id=w.vendor_id JOIN lb_work_heads h ON h.id=w.work_head_id
                               JOIN lb_work_head_names n ON n.id=h.name_id JOIN lb_wo_revisions r ON r.id=w.current_revision_id WHERE w.id=?""", (wo_id,))


# ------------------------------------------------------------------ the period and its man-days
def _period(ctx: Ctx, site: dict, until=None) -> tuple[dt.date, dt.date]:
    last = db.row(ctx.conn, "SELECT MAX(period_to) d FROM lb_payment_lists WHERE site_id=?", (site["id"],))["d"]
    first = db.row(ctx.conn, """SELECT MIN(d.day) d FROM lb_attendance_days d JOIN lb_attendance_entries e ON e.day_id=d.id WHERE d.site_id=? AND e.wo_id IS NOT NULL""", (site["id"],))["d"]
    today = core.today()
    start, end = pr.next_period(dt.date.fromisoformat(last) if last else None, dt.date.fromisoformat(first) if first else None, today,
                                masters.setting(ctx, ctx.company_id, "week_start"))
    if until not in (None, ""):
        end = att.parse_day(until, "Period end")
        if end < start or end > today:
            raise RuleError("The period must end between %s and today" % start.isoformat())
        return start, end
    # a week in which nobody entered any labour has nothing to pay: the period runs on to the end of the first week that has some
    while end < today and not db.row(ctx.conn, """SELECT 1 FROM lb_attendance_days d JOIN lb_attendance_entries e ON e.day_id=d.id
                                                  WHERE d.site_id=? AND d.day>=? AND d.day<=? AND e.wo_id IS NOT NULL LIMIT 1""", (site["id"], start.isoformat(), end.isoformat())):
        end = min(end + dt.timedelta(days=7), today)
    return start, end


def _man_days(ctx: Ctx, site_id: str, end: dt.date) -> tuple[dict, list[str]]:
    """(man-days still to be paid per work order, days up to the period end that have labour but are not approved yet).

    To be paid = all approved man-days up to the end of the period, less those already in a finally approved list.
    Counting this way, and not only the dates inside the period, means labour approved (or attached to its work
    order) after its week was paid comes into the next list, and nothing is paid twice.
    """
    per_wo: dict[str, list] = {}
    open_days = set()
    for r in db.rows(ctx.conn, """SELECT d.day, d.status, e.wo_id, l.prw_full, l.prw_half, l.nmr_full, l.nmr_half, l.nmr_ot_hours FROM lb_attendance_days d
                                  JOIN lb_attendance_entries e ON e.day_id=d.id JOIN lb_attendance_lines l ON l.entry_id=e.id
                                  WHERE d.site_id=? AND d.day<=? AND e.wo_id IS NOT NULL""", (site_id, end.isoformat())):
        if r["status"] == "approved":
            per_wo.setdefault(r["wo_id"], []).append(r)
        else:
            open_days.add(r["day"])
    paid = {r["wo_id"]: _d(r["md"]) for r in db.rows(ctx.conn, """SELECT r.wo_id, SUM(r.man_days) md FROM lb_payment_rows r JOIN lb_payment_lists p ON p.id=r.list_id
                                                                  WHERE p.site_id=? AND p.status='approved' GROUP BY r.wo_id""", (site_id,))}
    due = {w: float(_d(mandays.totals(lines)["total"]) - paid.get(w, ZERO)) for w, lines in per_wo.items()}
    return due, sorted(open_days)


def _build_rows(ctx: Ctx, list_id: str, site_id: str, end: dt.date, working_days: int, number: str) -> list[str]:
    days, open_days = _man_days(ctx, site_id, end)
    ctx.conn.execute("DELETE FROM lb_payment_rows WHERE list_id=?", (list_id,))
    today = core.today().isoformat()
    live = lambda f: f["status"] == ws.ACTIVE and not (f["expiry_date"] and f["expiry_date"] < today)          # no weekly payment on an expired work order until it is revised
    from . import weekly                                         # imported here: it builds on bills, which build on this module's tables
    billed_weekly = weekly.order_ids(ctx, site_id)                # these get the week's bill instead of an advance (weekly.build_rows)
    facts = sorted((f for f in (_wo_facts(ctx, w) for w in days if w not in billed_weekly) if f and live(f) and days[f["id"]] > 0), key=lambda f: (f["vendor"].lower(), f["number"]))
    for n, f in enumerate(facts, 1):
        md = days[f["id"]]
        rate = _d(f["weekly_advance_per_person"])
        rec = pr.recommended(md, working_days, rate)
        ctx.conn.execute("""INSERT INTO lb_payment_rows(id, list_id, line_no, wo_id, vendor_id, man_days, persons, rate_per_person, recommended_amount, actual_amount, payment_ref)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                         (db.new_id(), list_id, n, f["id"], f["vendor_id"], inputs.db_num(md), inputs.db_num(pr.persons(md, working_days)), inputs.db_num(rate),
                          inputs.db_num(rec), inputs.db_num(rec), "%s-%02d" % (number, n)))
    return open_days


def _next_number(ctx: Ctx, site: dict) -> str:
    key = "labour.wp.%s" % site["id"]
    ctx.conn.execute("INSERT INTO counters(key, value) VALUES (?,0) ON CONFLICT(key) DO NOTHING", (key,))
    ctx.conn.execute("UPDATE counters SET value=value+1 WHERE key=?", (key,))
    return "WP/%s/%04d" % (site["code"], ctx.conn.execute("SELECT value FROM counters WHERE key=?", (key,)).fetchone()[0])


# ------------------------------------------------------------------ preparing a list
def preview(ctx: Ctx, site_id) -> dict:
    """What generating would do now: the period, and the days in it that are not approved yet."""
    a = acc.load(ctx)
    site = att._site(ctx, site_id)
    acc.need(a, scope.PAY_VIEW, site["id"], "see weekly payment lists")
    draft = db.row(ctx.conn, "SELECT id, number FROM lb_payment_lists WHERE site_id=? AND status<>'approved'", (site["id"],))
    out = {"project": {"id": site["id"], "code": site["code"], "name": site["name"]}, "open_list": draft, "can_generate": a.can(scope.PAY_PREPARE, site["id"]) and not draft,
           "period_from": None, "period_to": None, "unapproved_days": [], "reason": None}
    if draft:
        out["reason"] = "%s is not finally approved yet. Finish it before making the next list." % draft["number"]
        return out
    try:
        start, end = _period(ctx, site)
    except RuleError as e:
        out.update(can_generate=False, reason=str(e))
        return out
    out.update(period_from=start.isoformat(), period_to=end.isoformat(), unapproved_days=_man_days(ctx, site["id"], end)[1])
    return out


def generate(ctx: Ctx, data: dict) -> dict:
    """Makes the next list of a project. One list at a time: the last one must be finally approved first."""
    a = acc.load(ctx)
    site = _open_site(ctx, data.get("site_id"))
    acc.need(a, scope.PAY_PREPARE, site["id"], "generate the weekly payment list")
    draft = db.row(ctx.conn, "SELECT number FROM lb_payment_lists WHERE site_id=? AND status<>'approved'", (site["id"],))
    if draft:
        raise RuleError("%s is not finally approved yet. Finish it, or regenerate it, before making the next list." % draft["number"])
    start, end = _period(ctx, site, data.get("period_to"))
    working = int(masters.setting(ctx, ctx.company_id, "working_days_per_week"))
    lid, number, now = db.new_id(), _next_number(ctx, site), core.now()
    ctx.conn.execute("""INSERT INTO lb_payment_lists(id, company_id, site_id, number, period_from, period_to, working_days, status, created_by, created_at, updated_at)
                        VALUES (?,?,?,?,?,?,?,'draft',?,?,?)""", (lid, ctx.company_id, site["id"], number, start.isoformat(), end.isoformat(), working, ctx.id, now, now))
    open_days = _build_rows(ctx, lid, site["id"], end, working, number)
    from . import weekly
    skipped = weekly.build_rows(ctx, _list(ctx, lid))
    if not db.row(ctx.conn, "SELECT 1 FROM lb_payment_rows WHERE list_id=? LIMIT 1", (lid,)):
        why = ("Labour was entered on %s but the daily labour report is not approved yet. Approve it first." % ", ".join(inputs.nice_date(d) for d in open_days[:5])) if open_days \
            else "No approved labour is waiting to be paid."
        raise RuleError("There is nothing to pay for %s to %s. %s%s" % (inputs.nice_date(start.isoformat()), inputs.nice_date(end.isoformat()), why, (" " + " ".join(skipped)) if skipped else ""))
    core.log(ctx.conn, "lb_payment_list", lid, ctx.id, "Generated", "%s to %s" % (inputs.nice_date(start.isoformat()), inputs.nice_date(end.isoformat())))
    core.emit(ctx, "labour.payment_list.generated", "lb_payment_list", lid, ctx.id, ctx.company_id, number=number, site_id=site["id"], period_from=start.isoformat(), period_to=end.isoformat())
    return get_list(ctx, lid)


def regenerate(ctx: Ctx, list_id) -> dict:
    """Works the draft out again from the attendance as it stands now. Every amount typed into it is replaced."""
    pl = _list(ctx, list_id)
    a = acc.load(ctx)
    acc.need(a, scope.PAY_PREPARE, pl["site_id"], "regenerate the weekly payment list")
    _open_site(ctx, pl["site_id"])
    if pl["status"] != pr.DRAFT:
        raise RuleError("Only a draft can be regenerated. This list is %s." % pr.STATUS_NAMES[pl["status"]].lower())
    _build_rows(ctx, pl["id"], pl["site_id"], dt.date.fromisoformat(pl["period_to"]), pl["working_days"], pl["number"])
    from . import weekly
    weekly.build_rows(ctx, pl)
    ctx.conn.execute("UPDATE lb_payment_lists SET updated_at=? WHERE id=?", (core.now(), pl["id"]))
    core.log(ctx.conn, "lb_payment_list", pl["id"], ctx.id, "Regenerated from attendance")
    return get_list(ctx, pl["id"])


def discard(ctx: Ctx, list_id) -> dict:
    """Removes a draft made by mistake (wrong period). Its number is not reused."""
    pl = _list(ctx, list_id)
    acc.need(acc.load(ctx), scope.PAY_PREPARE, pl["site_id"], "discard a draft payment list")
    if pl["status"] != pr.DRAFT:
        raise RuleError("Only a draft can be discarded")
    from . import weekly
    weekly.on_discard(ctx, pl)
    ctx.conn.execute("DELETE FROM lb_payment_rows WHERE list_id=?", (pl["id"],))
    ctx.conn.execute("DELETE FROM lb_payment_lists WHERE id=?", (pl["id"],))
    core.emit(ctx, "labour.payment_list.discarded", "lb_payment_list", pl["id"], ctx.id, ctx.company_id, number=pl["number"], site_id=pl["site_id"])
    return {"ok": True}


def update_row(ctx: Ctx, row_id, data: dict) -> dict:
    """Changes the amount, remarks or hold of one row: by the QS or PM on a draft, by the Managing Partner at final approval."""
    r = db.row(ctx.conn, "SELECT r.*, p.site_id, p.status, p.company_id FROM lb_payment_rows r JOIN lb_payment_lists p ON p.id=r.list_id WHERE r.id=? AND p.company_id=?",
               (row_id if isinstance(row_id, str) else "", ctx.company_id))
    if not r:
        raise NotFound("Row not found")
    a = acc.load(ctx)
    acc.need(a, scope.PAY_VIEW, r["site_id"], "see weekly payment lists")
    if not pr.can_edit_rows(r["status"], a.can(scope.PAY_PREPARE, r["site_id"]), a.can(scope.PAY_FINAL, r["site_id"])):
        raise Forbidden("This list cannot be changed by you now" if r["status"] != pr.APPROVED else "An approved list cannot be edited")
    _open_site(ctx, r["site_id"])
    hold = inputs.flag(data["hold"]) if "hold" in data else bool(r["hold"])
    reason = inputs.text(data["hold_reason"] if "hold_reason" in data else r["hold_reason"], "Reason for the hold", 300) if hold else None
    if r["bill_id"]:
        # the amount of a bill row is the bill's net payable: it is changed in the bill, never here. The row can only be held.
        if hold and not reason:
            raise RuleError("Say why this row is on hold")
        note = inputs.text(data["remarks"] if "remarks" in data else r["remarks"], "Remarks", 300)
        if (bool(r["hold"]), r["hold_reason"], r["remarks"]) != (hold, reason, note):
            ctx.conn.execute("UPDATE lb_payment_rows SET remarks=?, hold=?, hold_reason=? WHERE id=?", (note, 1 if hold else 0, reason, r["id"]))
            ctx.conn.execute("UPDATE lb_payment_lists SET updated_at=? WHERE id=?", (core.now(), r["list_id"]))
            core.emit(ctx, "labour.payment_row.changed", "lb_payment_list", r["list_id"], ctx.id, ctx.company_id, row=r["id"], payment_ref=r["payment_ref"],
                      old={"hold": bool(r["hold"]), "hold_reason": r["hold_reason"]}, new={"hold": hold, "hold_reason": reason})
        return get_list(ctx, r["list_id"])
    actual = inputs.money(data["actual_amount"], "Actual amount") if data.get("actual_amount") not in (None, "") else (_d(r["actual_amount"]) if "actual_amount" not in data else None)
    if actual is None:
        raise RuleError("Actual amount is required")
    remarks = inputs.text(data["remarks"] if "remarks" in data else r["remarks"], "Remarks", 300)
    pr.check_row(_d(r["recommended_amount"]), actual, remarks, hold, reason)
    old = {"actual_amount": float(r["actual_amount"]), "remarks": r["remarks"], "hold": bool(r["hold"]), "hold_reason": r["hold_reason"]}
    new = {"actual_amount": float(actual), "remarks": remarks, "hold": hold, "hold_reason": reason}
    if old != new:
        ctx.conn.execute("UPDATE lb_payment_rows SET actual_amount=?, remarks=?, hold=?, hold_reason=? WHERE id=?", (inputs.db_num(actual), remarks, 1 if hold else 0, reason, r["id"]))
        ctx.conn.execute("UPDATE lb_payment_lists SET updated_at=? WHERE id=?", (core.now(), r["list_id"]))
        core.emit(ctx, "labour.payment_row.changed", "lb_payment_list", r["list_id"], ctx.id, ctx.company_id, row=r["id"], payment_ref=r["payment_ref"], old=old, new=new)
    return get_list(ctx, r["list_id"])


# ------------------------------------------------------------------ approving
def _check_rows(ctx: Ctx, pl: dict) -> list[dict]:
    rows = db.rows(ctx.conn, "SELECT * FROM lb_payment_rows WHERE list_id=? ORDER BY line_no", (pl["id"],))
    if not rows:
        raise RuleError("This list has no rows: no work order has approved attendance in the period")
    for r in rows:
        if r["bill_id"]:                                          # a weekly bill: its own checks run when it is submitted, certified and approved
            if r["hold"] and not r["hold_reason"]:
                raise RuleError("Say why %s is on hold" % r["payment_ref"])
            continue
        f = _wo_facts(ctx, r["wo_id"])
        pr.check_row(_d(r["recommended_amount"]), _d(r["actual_amount"]), r["remarks"], bool(r["hold"]), r["hold_reason"])
        pr.check_within_value("%s, %s" % (f["vendor"], f["number"]), exposure(ctx, r["wo_id"], pl["id"])["committed"], pr.payable(r["actual_amount"], r["hold"]), _d(f["value"]))
    return rows


def _partners(ctx: Ctx) -> list[str]:
    return [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_global_roles WHERE company_id=? AND role=?", (ctx.company_id, scope.MANAGING_PARTNER))]


def _team(ctx: Ctx, site_id: str, roles: tuple) -> list[str]:
    return [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id, role FROM lb_project_members WHERE site_id=? AND active=1", (site_id,)) if r["role"] in roles]


def _link(list_id: str) -> str:
    return "#/labour/payments/" + list_id


def pm_approve(ctx: Ctx, list_id, remarks=None) -> dict:
    pl = _list(ctx, list_id)
    acc.need(acc.load(ctx), scope.PAY_PM_APPROVE, pl["site_id"], "approve the weekly payment list")
    _open_site(ctx, pl["site_id"])
    if pl["status"] != pr.DRAFT:
        raise RuleError("This list is not a draft")
    _check_rows(ctx, pl)
    from . import weekly
    weekly.on_pm_approve(ctx, pl)
    note = inputs.text(remarks, "Comment", 500)
    now = core.now()
    ctx.conn.execute("UPDATE lb_payment_lists SET status='pm_approved', pm_approved_by=?, pm_approved_at=?, last_remarks=NULL, updated_at=? WHERE id=?", (ctx.id, now, now, pl["id"]))
    core.log(ctx.conn, "lb_payment_list", pl["id"], ctx.id, "Approved by the project manager", note)
    core.emit(ctx, "labour.payment_list.pm_approved", "lb_payment_list", pl["id"], ctx.id, ctx.company_id, number=pl["number"], remarks=note)
    core.notify(ctx.conn, _partners(ctx), "Weekly payment list %s is waiting for your final approval" % pl["number"], _link(pl["id"]), skip=ctx.id)
    return get_list(ctx, pl["id"])


def send_back(ctx: Ctx, list_id, remarks) -> dict:
    """The Managing Partner returns a list to the PM with a comment; it becomes a draft again."""
    pl = _list(ctx, list_id)
    acc.need(acc.load(ctx), scope.PAY_FINAL, pl["site_id"], "return the weekly payment list")
    _open_site(ctx, pl["site_id"])
    if pl["status"] != pr.PM_APPROVED:
        raise RuleError("Only a list waiting for final approval can be returned")
    note = inputs.text(remarks, "A comment saying what to change", 500, required=True)
    from . import weekly
    weekly.on_return(ctx, pl, note)
    ctx.conn.execute("UPDATE lb_payment_lists SET status='draft', pm_approved_by=NULL, pm_approved_at=NULL, last_remarks=?, updated_at=? WHERE id=?", (note, core.now(), pl["id"]))
    core.log(ctx.conn, "lb_payment_list", pl["id"], ctx.id, "Returned", note)
    core.emit(ctx, "labour.payment_list.returned", "lb_payment_list", pl["id"], ctx.id, ctx.company_id, number=pl["number"], remarks=note)
    core.notify(ctx.conn, _team(ctx, pl["site_id"], ("pm", "qs")), "Weekly payment list %s was returned: %s" % (pl["number"], note[:120]), _link(pl["id"]), skip=ctx.id)
    return get_list(ctx, pl["id"])


def final_approve(ctx: Ctx, list_id, remarks=None) -> dict:
    """Final approval. Every row with an amount becomes an advance on its work order, and the approved days up to the period end are locked."""
    pl = _list(ctx, list_id)
    acc.need(acc.load(ctx), scope.PAY_FINAL, pl["site_id"], "give the final approval")
    _open_site(ctx, pl["site_id"])
    if pl["status"] != pr.PM_APPROVED:
        raise RuleError("This list is waiting for the project manager's approval first" if pl["status"] == pr.DRAFT else "This list is already approved")
    rows = _check_rows(ctx, pl)
    note = inputs.text(remarks, "Comment", 500)
    now = core.now()
    from . import weekly
    weekly.on_final(ctx, pl)                                       # the weekly bills on the list are approved with it; they are paid as bills, not as advances
    rows = db.rows(ctx.conn, "SELECT * FROM lb_payment_rows WHERE list_id=? ORDER BY line_no", (pl["id"],))
    for r in rows:
        amount = pr.payable(r["actual_amount"], r["hold"])
        if amount <= 0 or r["bill_id"]:
            continue
        aid = db.new_id()
        ctx.conn.execute("""INSERT INTO lb_advances(id, company_id, site_id, wo_id, vendor_id, kind, reference, list_id, reason, amount, status, requested_by, requested_at, decided_by, decided_at)
                            VALUES (?,?,?,?,?,1,?,?,?,?,'approved',?,?,?,?)""",
                         (aid, ctx.company_id, pl["site_id"], r["wo_id"], r["vendor_id"], r["payment_ref"], pl["id"], "Weekly payment %s to %s" % (inputs.nice_date(pl["period_from"]), inputs.nice_date(pl["period_to"])),
                          inputs.db_num(amount), pl["created_by"], pl["created_at"], ctx.id, now))
        ctx.conn.execute("UPDATE lb_payment_rows SET advance_id=? WHERE id=?", (aid, r["id"]))
    ctx.conn.execute("UPDATE lb_payment_lists SET status='approved', approved_by=?, approved_at=?, updated_at=? WHERE id=?", (ctx.id, now, now, pl["id"]))
    ctx.conn.execute("UPDATE lb_attendance_days SET locked_by_list_id=? WHERE site_id=? AND day<=? AND status='approved' AND locked_by_list_id IS NULL", (pl["id"], pl["site_id"], pl["period_to"]))
    core.log(ctx.conn, "lb_payment_list", pl["id"], ctx.id, "Final approval", note)
    core.emit(ctx, "labour.payment_list.approved", "lb_payment_list", pl["id"], ctx.id, ctx.company_id, number=pl["number"], remarks=note,
              amount=float(sum(pr.payable(r["actual_amount"], r["hold"]) for r in rows)))
    accounts = [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_global_roles WHERE company_id=? AND role=?", (ctx.company_id, scope.ACCOUNTS))]
    core.notify(ctx.conn, accounts + _team(ctx, pl["site_id"], ("pm", "qs")), "Weekly payment list %s is approved and ready to pay" % pl["number"], _link(pl["id"]), skip=ctx.id)
    return get_list(ctx, pl["id"])


# ------------------------------------------------------------------ reading lists
def _row_out(ctx: Ctx, pl: dict, r: dict, today: dt.date) -> dict:
    f = _wo_facts(ctx, r["wo_id"])
    if r["bill_id"]:
        from . import weekly
        return weekly.row_out(ctx, pl, r, f)
    ex = exposure(ctx, r["wo_id"], pl["id"] if pl["status"] != pr.APPROVED else None)
    adv = db.row(ctx.conn, "SELECT status, amount, paid_amount, pay_date, pay_ref, cancelled_by, cancelled_at, cancel_reason FROM lb_advances WHERE id=?", (r["advance_id"],)) if r["advance_id"] else None
    gone = bool(adv and adv["cancelled_at"])
    since = ex["last_bill"] or f["start_date"]                    # from the last approved RA bill, or the start of the work order if there is none yet
    weeks = pr.weeks_since(dt.date.fromisoformat(since) if since else None, today)
    pct = pr.paid_pct(ex["paid"], f["value"])
    return {"id": r["id"], "kind": "advance", "line_no": r["line_no"], "wo_id": r["wo_id"], "number": f["number"], "vendor_id": r["vendor_id"], "vendor": f["vendor"], "vendor_code": f["vendor_code"],
            "work_head": f["work_head"], "man_days": float(r["man_days"]), "persons": float(r["persons"]), "rate_per_person": float(r["rate_per_person"]),
            "recommended_amount": float(r["recommended_amount"]), "actual_amount": float(r["actual_amount"]), "remarks": r["remarks"], "hold": bool(r["hold"]), "hold_reason": r["hold_reason"],
            "payable": float(pr.payable(r["actual_amount"], r["hold"])), "payment_ref": r["payment_ref"],
            "advance_outstanding": float(ex["outstanding"]), "committed": float(ex["committed"]), "paid_to_date": float(ex["paid"]), "wo_value": float(f["value"]), "paid_pct": pct,
            "paid_warning": pct is not None and pct > pr.PAID_WARNING_PCT, "weeks_since_bill": weeks, "bill_warning": weeks is not None and weeks > pr.BILL_WARNING_WEEKS,
            "advance_id": r["advance_id"], "cancelled": gone, "cancel_reason": adv["cancel_reason"] if gone else None, "cancelled_by_name": _name(ctx, adv["cancelled_by"]) if gone else None,
            "cancelled_at": adv["cancelled_at"] if gone else None,
            "can_cancel": bool(adv and not gone and (adv["status"] == pr.ADV_APPROVED or (adv["status"] == pr.PAID and _d(adv["paid_amount"]) < _d(adv["amount"])))),
            "pay_status": ("cancelled" if gone and adv["status"] == pr.REJECTED else adv["status"]) if adv else None,
            "pay_status_name": (("Cancelled" if adv["status"] == pr.REJECTED else "Paid in part, balance cancelled") if gone else pr.ADVANCE_STATUS_NAMES[adv["status"]]) if adv else ("On hold" if r["hold"] else None),
            "paid_amount": float(adv["paid_amount"]) if adv and adv["paid_amount"] is not None else None, "pay_date": adv["pay_date"] if adv else None, "pay_ref": adv["pay_ref"] if adv else None}


def _progress(ctx: Ctx, pl: dict) -> dict:
    """How far an approved list has been paid: rows to pay, rows paid, rows cancelled, and the amounts."""
    out = {"pay_rows": 0, "pay_rows_paid": 0, "pay_rows_cancelled": 0, "paid_total": 0.0, "unpaid_total": 0.0, "pay_state": None}
    if pl["status"] != pr.APPROVED:
        return out
    for r in db.rows(ctx.conn, "SELECT * FROM lb_payment_rows WHERE list_id=?", (pl["id"],)):
        if r["bill_id"]:
            b = db.row(ctx.conn, "SELECT status, net_payable, paid_amount FROM lb_bills WHERE id=?", (r["bill_id"],))
            if not b or b["status"] != "approved" or _d(b["net_payable"]) <= 0:
                continue                                          # held, or nothing to pay on it
            due, paid, cancelled = _d(b["net_payable"]), _d(b["paid_amount"]), False
        else:
            ad = db.row(ctx.conn, "SELECT status, amount, paid_amount, cancelled_at FROM lb_advances WHERE id=?", (r["advance_id"],)) if r["advance_id"] else None
            if not ad:
                continue
            due, paid, cancelled = _d(ad["amount"]), (_d(ad["paid_amount"]) if ad["status"] == pr.PAID else ZERO), bool(ad["cancelled_at"])
        out["pay_rows"] += 1
        out["paid_total"] += float(paid)
        if cancelled:
            out["pay_rows_cancelled"] += 1
        elif paid >= due:
            out["pay_rows_paid"] += 1
        else:
            out["unpaid_total"] += float(due - paid)
    done = out["pay_rows_paid"] + out["pay_rows_cancelled"]
    out["pay_state"] = "none" if not out["pay_rows"] else ("full" if done == out["pay_rows"] else ("part" if done or out["paid_total"] else "unpaid"))
    return out


def _summary(ctx: Ctx, pl: dict, sites: dict) -> dict:
    rows = db.rows(ctx.conn, "SELECT actual_amount, hold FROM lb_payment_rows WHERE list_id=?", (pl["id"],))
    return {**_progress(ctx, pl), "id": pl["id"], "number": pl["number"], "site_id": pl["site_id"], "project_code": sites[pl["site_id"]]["code"], "project_name": sites[pl["site_id"]]["name"],
            "period_from": pl["period_from"], "period_to": pl["period_to"], "status": pl["status"], "status_name": pr.STATUS_NAMES[pl["status"]], "rows": len(rows),
            "list_total": float(sum(pr.payable(r["actual_amount"], r["hold"]) for r in rows)), "created_by_name": _name(ctx, pl["created_by"]), "created_at": pl["created_at"],
            "pm_approved_by_name": _name(ctx, pl["pm_approved_by"]), "pm_approved_at": pl["pm_approved_at"], "approved_by_name": _name(ctx, pl["approved_by"]), "approved_at": pl["approved_at"]}


def list_lists(ctx: Ctx) -> dict:
    """Every list this person may see, newest first, with the projects he can generate one for and what is waiting to be paid."""
    a = acc.load(ctx)
    acc.need(a, scope.PAY_VIEW, what="see weekly payment lists")
    sites = {s["id"]: s for s in db.rows(ctx.conn, "SELECT id, code, name FROM sites WHERE company_id=?", (ctx.company_id,))}
    ok = lambda sid: a.sees_project(sid) and a.can(scope.PAY_VIEW, sid)
    lists = [_summary(ctx, p, sites) for p in db.rows(ctx.conn, "SELECT * FROM lb_payment_lists WHERE company_id=? ORDER BY period_to DESC, number DESC", (ctx.company_id,)) if ok(p["site_id"])]
    busy = {r["site_id"] for r in db.rows(ctx.conn, "SELECT DISTINCT site_id FROM lb_work_orders WHERE company_id=? AND status='active'", (ctx.company_id,))}
    projects = [{"id": s["id"], "code": s["code"], "name": s["name"], "can_generate": a.can(scope.PAY_PREPARE, s["id"]), "can_request_advance": a.can(scope.ADVANCE_REQUEST, s["id"])}
                for s in sorted(sites.values(), key=lambda x: x["code"]) if s["id"] in busy and ok(s["id"])]
    advances = [x for x in (_advance_out(ctx, r) for r in db.rows(ctx.conn, "SELECT * FROM lb_advances WHERE company_id=? ORDER BY requested_at DESC", (ctx.company_id,)) if ok(r["site_id"]))]
    return {"lists": lists, "projects": projects, "advances": advances,
            "can": {"final": a.can(scope.PAY_FINAL), "mark_paid": a.can(scope.PAY_MARK_PAID), "request_advance": a.can(scope.ADVANCE_REQUEST),
                    "cancel": a.can(scope.PAY_MARK_PAID) or a.can(scope.PAY_FINAL)}}


def get_list(ctx: Ctx, list_id) -> dict:
    a = acc.load(ctx)
    pl = _list(ctx, list_id)
    acc.need(a, scope.PAY_VIEW, pl["site_id"], "see weekly payment lists")
    sites = {s["id"]: s for s in db.rows(ctx.conn, "SELECT id, code, name FROM sites WHERE company_id=?", (ctx.company_id,))}
    out = _summary(ctx, pl, sites)
    today = core.today()
    out["rows"] = [_row_out(ctx, pl, r, today) for r in db.rows(ctx.conn, "SELECT * FROM lb_payment_rows WHERE list_id=? ORDER BY line_no", (pl["id"],))]
    out["advance_total"] = sum(r["payable"] for r in out["rows"] if r["kind"] == "advance")
    out["bill_total"] = sum(r["payable"] for r in out["rows"] if r["kind"] == "bill")
    out["list_total"] = out["advance_total"] + out["bill_total"]          # bill rows are read from their bills, so the total is worked out here
    out["working_days"] = pl["working_days"]
    out["last_remarks"] = pl["last_remarks"]
    out["unapproved_days"] = _man_days(ctx, pl["site_id"], dt.date.fromisoformat(pl["period_to"]))[1] if pl["status"] == pr.DRAFT else []
    prep, final = a.can(scope.PAY_PREPARE, pl["site_id"]), a.can(scope.PAY_FINAL, pl["site_id"])
    out["can"] = {"edit": pr.can_edit_rows(pl["status"], prep, final), "regenerate": pl["status"] == pr.DRAFT and prep, "discard": pl["status"] == pr.DRAFT and prep,
                  "pm_approve": pl["status"] == pr.DRAFT and a.can(scope.PAY_PM_APPROVE, pl["site_id"]), "final_approve": pl["status"] == pr.PM_APPROVED and final,
                  "return": pl["status"] == pr.PM_APPROVED and final, "mark_paid": pl["status"] == pr.APPROVED and a.can(scope.PAY_MARK_PAID), "documents": pl["status"] == pr.APPROVED,
                  "cancel": pl["status"] == pr.APPROVED and (a.can(scope.PAY_MARK_PAID) or final)}
    out["history"] = [{"at": r["at"], "actor": _name(ctx, r["actor_id"]) or "System", "action": r["action"], "remarks": r["remarks"]}
                      for r in db.rows(ctx.conn, "SELECT at, actor_id, action, remarks FROM timeline WHERE entity_type='lb_payment_list' AND entity_id=? ORDER BY id", (pl["id"],))]
    return out


# ------------------------------------------------------------------ advances: the ledger, ad hoc requests, paying
def _advance_out(ctx: Ctx, r: dict) -> dict:
    f = _wo_facts(ctx, r["wo_id"])
    paid = _d(r["paid_amount"]) if r["status"] == pr.PAID else ZERO
    return {"id": r["id"], "kind": r["kind"], "kind_name": pr.KIND_NAMES[r["kind"]], "reference": r["reference"], "list_id": r["list_id"], "wo_id": r["wo_id"], "number": f["number"],
            "site_id": r["site_id"], "vendor_id": r["vendor_id"], "vendor": f["vendor"], "reason": r["reason"], "needed_by": r["needed_by"], "amount": float(r["amount"]),
            "status": r["status"],
            "status_name": ("Cancelled" if r["status"] == pr.REJECTED else "Paid in part, balance cancelled") if r["cancelled_at"] else pr.ADVANCE_STATUS_NAMES[r["status"]], "requested_by_name": _name(ctx, r["requested_by"]), "requested_at": r["requested_at"],
            "decided_by_name": _name(ctx, r["decided_by"]), "decided_at": r["decided_at"], "decision_remarks": r["decision_remarks"],
            "paid_amount": float(r["paid_amount"]) if r["paid_amount"] is not None else None, "pay_date": r["pay_date"], "pay_ref": r["pay_ref"],
            "recovered_amount": float(r["recovered_amount"]), "advance_outstanding": float(paid - _d(r["recovered_amount"])),
            "cancelled": bool(r["cancelled_at"]), "cancel_reason": r["cancel_reason"], "cancelled_by_name": _name(ctx, r["cancelled_by"]), "cancelled_at": r["cancelled_at"],
            "unapproved": bool(r["unapproved"])}


def ledger(ctx: Ctx, wo_id) -> dict:
    """The advance ledger of one work order: every advance, what was paid and what is still outstanding."""
    a = acc.load(ctx)
    wo = db.row(ctx.conn, "SELECT id, site_id FROM lb_work_orders WHERE id=? AND company_id=?", (wo_id if isinstance(wo_id, str) else "", ctx.company_id))
    if not wo:
        raise NotFound("Work order not found")
    acc.need(a, scope.PAY_VIEW, wo["site_id"], "see advances")
    ex, f = exposure(ctx, wo["id"]), _wo_facts(ctx, wo["id"])
    rows = [_advance_out(ctx, r) for r in db.rows(ctx.conn, "SELECT * FROM lb_advances WHERE wo_id=? ORDER BY requested_at, reference", (wo["id"],))]
    return {"wo_id": wo["id"], "number": f["number"], "vendor": f["vendor"], "wo_value": float(f["value"]), "advances": rows, "paid_to_date": float(ex["paid"]),
            "recovered_amount": float(ex["recovered"]), "advance_outstanding": float(ex["outstanding"]), "committed": float(ex["committed"]), "paid_pct": pr.paid_pct(ex["paid"], f["value"]),
            "can_request": a.can(scope.ADVANCE_REQUEST, wo["site_id"]) and f["status"] == ws.ACTIVE}


def _advance(ctx: Ctx, advance_id) -> dict:
    r = db.row(ctx.conn, "SELECT * FROM lb_advances WHERE id=? AND company_id=?", (advance_id if isinstance(advance_id, str) else "", ctx.company_id))
    if not r:
        raise NotFound("Advance not found")
    return r


def request_advance(ctx: Ctx, data: dict) -> dict:
    """An ad hoc advance (mobilisation, festival, urgent): the PM asks, against one active work order."""
    a = acc.load(ctx)
    f = _wo_facts(ctx, data.get("wo_id") if isinstance(data.get("wo_id"), str) else "")
    if not f or not db.row(ctx.conn, "SELECT 1 FROM lb_work_orders WHERE id=? AND company_id=?", (f["id"], ctx.company_id)):
        raise NotFound("Work order not found")
    acc.need(a, scope.ADVANCE_REQUEST, f["site_id"], "request an advance")
    site = _open_site(ctx, f["site_id"])
    if f["status"] != ws.ACTIVE:
        raise RuleError("An advance can be requested only on an active work order")
    amount = inputs.money(data.get("amount"), "Amount")
    if amount is None or amount <= 0:
        raise RuleError("Amount must be more than zero")
    reason = inputs.text(data.get("reason"), "Reason", 300, required=True)
    needed = inputs.date(data.get("needed_by"), "Date needed")
    pr.check_within_value("%s, %s" % (f["vendor"], f["number"]), exposure(ctx, f["id"])["committed"], amount, _d(f["value"]))
    key = "labour.adv.%s" % f["site_id"]
    ctx.conn.execute("INSERT INTO counters(key, value) VALUES (?,0) ON CONFLICT(key) DO NOTHING", (key,))
    ctx.conn.execute("UPDATE counters SET value=value+1 WHERE key=?", (key,))
    ref = "ADV/%s/%04d" % (site["code"], ctx.conn.execute("SELECT value FROM counters WHERE key=?", (key,)).fetchone()[0])
    aid = db.new_id()
    ctx.conn.execute("""INSERT INTO lb_advances(id, company_id, site_id, wo_id, vendor_id, kind, reference, reason, needed_by, amount, status, requested_by, requested_at)
                        VALUES (?,?,?,?,?,2,?,?,?,?,'requested',?,?)""", (aid, ctx.company_id, f["site_id"], f["id"], f["vendor_id"], ref, reason, needed, inputs.db_num(amount), ctx.id, core.now()))
    core.emit(ctx, "labour.advance.requested", "lb_advance", aid, ctx.id, ctx.company_id, reference=ref, wo=f["number"], amount=float(amount), reason=reason)
    core.notify(ctx.conn, _partners(ctx), "Advance %s of Rs. %s for %s is waiting for your approval" % (ref, core.inr(amount), f["vendor"]), "#/labour/payments", skip=ctx.id)
    return _advance_out(ctx, _advance(ctx, aid))


def decide_advance(ctx: Ctx, advance_id, approve: bool, remarks=None) -> dict:
    r = _advance(ctx, advance_id)
    acc.need(acc.load(ctx), scope.PAY_FINAL, r["site_id"], "decide an advance")
    _open_site(ctx, r["site_id"])
    if r["status"] != pr.REQUESTED:
        raise RuleError("This advance has already been decided")
    note = inputs.text(remarks, "A reason for rejecting" if not approve else "Remarks", 300, required=not approve)
    if approve:
        f = _wo_facts(ctx, r["wo_id"])
        pr.check_within_value("%s, %s" % (f["vendor"], f["number"]), exposure(ctx, r["wo_id"])["committed"], _d(r["amount"]), _d(f["value"]))
    ctx.conn.execute("UPDATE lb_advances SET status=?, decided_by=?, decided_at=?, decision_remarks=? WHERE id=?", (pr.ADV_APPROVED if approve else pr.REJECTED, ctx.id, core.now(), note, r["id"]))
    core.emit(ctx, "labour.advance.approved" if approve else "labour.advance.rejected", "lb_advance", r["id"], ctx.id, ctx.company_id, reference=r["reference"], remarks=note)
    accounts = [x["member_id"] for x in db.rows(ctx.conn, "SELECT member_id FROM lb_global_roles WHERE company_id=? AND role=?", (ctx.company_id, scope.ACCOUNTS))] if approve else []
    core.notify(ctx.conn, [r["requested_by"]] + accounts, "Advance %s was %s" % (r["reference"], "approved" if approve else "rejected: " + note), "#/labour/payments", skip=ctx.id)
    return _advance_out(ctx, _advance(ctx, r["id"]))


def cancel_advance(ctx: Ctx, advance_id, remarks) -> dict:
    """Accounts or the Managing Partner cancels an approved payment that will not be made (or the unpaid balance of one paid in
    part), with a reason. It leaves the payables queue. Nothing is deleted: who, when and why stay on the record."""
    r = _advance(ctx, advance_id)
    a = acc.load(ctx)
    acc.need(a, scope.PAY_VIEW, r["site_id"], "see advances")
    if not (a.can(scope.PAY_MARK_PAID, r["site_id"]) or a.can(scope.PAY_FINAL, r["site_id"])):
        raise Forbidden("Only Accounts or the Managing Partner can cancel an approved payment")
    if r["cancelled_at"]:
        raise RuleError("This payment is already cancelled")
    paid = _d(r["paid_amount"]) if r["status"] == pr.PAID else ZERO
    if r["status"] not in (pr.ADV_APPROVED, pr.PAID) or r["unapproved"] or _d(r["amount"]) - paid <= 0:
        raise RuleError("Only an approved payment that is not yet fully paid can be cancelled")
    why = inputs.text(remarks, "A reason for cancelling", 300, required=True)
    left = _d(r["amount"]) - paid
    ctx.conn.execute("UPDATE lb_advances SET status=?, cancelled_by=?, cancelled_at=?, cancel_reason=? WHERE id=?", (pr.PAID if paid > 0 else pr.REJECTED, ctx.id, core.now(), why, r["id"]))
    f = _wo_facts(ctx, r["wo_id"])
    core.log(ctx.conn, "lb_wo", r["wo_id"], ctx.id, "Payment %s cancelled" % r["reference"], "Rs. %s not paid. %s" % (core.inr(left), why))
    core.emit(ctx, "labour.advance.cancelled", "lb_advance", r["id"], ctx.id, ctx.company_id, reference=r["reference"], amount=float(left), reason=why)
    core.notify(ctx.conn, _partners(ctx) + _team(ctx, r["site_id"], ("pm", "qs")) + [r["requested_by"]],
                "%s cancelled the payment %s of Rs. %s to %s: %s" % (ctx.me.name, r["reference"], core.inr(left), f["vendor"], why[:120]),
                _link(r["list_id"]) if r["list_id"] else "#/labour/work-orders/" + r["wo_id"], skip=ctx.id)
    return _advance_out(ctx, _advance(ctx, r["id"]))


def mark_paid(ctx: Ctx, advance_id, data: dict) -> dict:
    """Accounts records that an approved advance was paid: the date, the bank or Tally reference and the amount.
    (When the Tally import is built it will do this by matching the payment reference.)"""
    r = _advance(ctx, advance_id)
    acc.need(acc.load(ctx), scope.PAY_MARK_PAID, r["site_id"], "mark an advance as paid")
    if r["status"] != pr.ADV_APPROVED:
        raise RuleError("Only an approved, unpaid advance can be marked as paid" if r["status"] != pr.PAID else "This advance is already marked as paid")
    day = att.parse_day(data.get("pay_date"), "Payment date")
    if day > core.today():
        raise RuleError("The payment date cannot be in the future")
    ref = inputs.text(data.get("pay_ref"), "Payment reference", 120, required=True)
    amount = inputs.money(data.get("paid_amount"), "Amount paid") if data.get("paid_amount") not in (None, "") else _d(r["amount"])
    if amount <= 0 or amount > _d(r["amount"]):
        raise RuleError("The amount paid must be more than zero and not more than the approved Rs. %s" % core.inr(_d(r["amount"])))
    ctx.conn.execute("UPDATE lb_advances SET status='paid', paid_amount=?, pay_date=?, pay_ref=?, pay_marked_by=?, pay_marked_at=? WHERE id=?",
                     (inputs.db_num(amount), day.isoformat(), ref, ctx.id, core.now(), r["id"]))
    paylog.screen_payment(ctx, paylog.ADVANCE, r, r["reference"], amount, day.isoformat(), ref)
    core.emit(ctx, "labour.advance.paid", "lb_advance", r["id"], ctx.id, ctx.company_id, reference=r["reference"], paid_amount=float(amount), pay_date=day.isoformat(), pay_ref=ref)
    return _advance_out(ctx, _advance(ctx, r["id"]))


def vendor_payments(ctx: Ctx, vendor_id: str, visible_sites) -> list[dict]:
    """Advances to one vendor on the projects the caller may see (for the vendor's page)."""
    return [_advance_out(ctx, r) for r in db.rows(ctx.conn, "SELECT * FROM lb_advances WHERE vendor_id=? AND status IN ('approved', 'paid') ORDER BY requested_at DESC", (vendor_id,))
            if visible_sites(r["site_id"])]


# ------------------------------------------------------------------ what waits on a person
def waiting(ctx: Ctx) -> list[dict]:
    a = acc.for_member(ctx, ctx.id)
    out = []
    for p in db.rows(ctx.conn, "SELECT p.*, s.code FROM lb_payment_lists p JOIN sites s ON s.id=p.site_id WHERE p.company_id=? AND p.status<>'approved' ORDER BY p.period_to", (ctx.company_id,)):
        mine = (p["status"] == pr.DRAFT and a.can(scope.PAY_PM_APPROVE, p["site_id"]) and a.sees_project(p["site_id"]) and
                db.row(ctx.conn, "SELECT 1 FROM lb_payment_rows WHERE list_id=? LIMIT 1", (p["id"],))) or (p["status"] == pr.PM_APPROVED and a.can(scope.PAY_FINAL, p["site_id"]))
        if mine:
            total = sum(pr.payable(r["actual_amount"], r["hold"]) for r in db.rows(ctx.conn, "SELECT actual_amount, hold FROM lb_payment_rows WHERE list_id=?", (p["id"],)))
            out.append({"kind": "Weekly payment list", "number": p["number"], "what": "%s, %s to %s" % (p["code"], inputs.nice_date(p["period_from"]), inputs.nice_date(p["period_to"])), "who": _name(ctx, p["created_by"]) or "",
                        "value": float(total), "href": _link(p["id"])})
    if a.can(scope.PAY_FINAL):
        for r in db.rows(ctx.conn, "SELECT * FROM lb_advances WHERE company_id=? AND status='requested' ORDER BY requested_at", (ctx.company_id,)):
            f = _wo_facts(ctx, r["wo_id"])
            out.append({"kind": "Labour advance", "number": r["reference"], "what": "%s, %s: %s" % (f["vendor"], f["number"], r["reason"] or ""), "who": _name(ctx, r["requested_by"]) or "",
                        "value": float(r["amount"]), "href": "#/labour/payments"})
    if a.can(scope.PAY_MARK_PAID):                                # Accounts: what is approved and still has to be paid and marked as paid
        per_list: dict = {}
        for r in db.rows(ctx.conn, "SELECT * FROM lb_advances WHERE company_id=? AND status='approved' ORDER BY decided_at", (ctx.company_id,)):
            if r["list_id"]:
                g = per_list.setdefault(r["list_id"], {"n": 0, "sum": ZERO})
                g["n"] += 1; g["sum"] += _d(r["amount"])
            else:
                f = _wo_facts(ctx, r["wo_id"])
                out.append({"kind": "Advance to pay", "number": r["reference"], "what": "%s, %s: %s" % (f["vendor"], f["number"], r["reason"] or ""), "who": _name(ctx, r["decided_by"]) or "",
                            "value": float(r["amount"]), "href": "#/labour/payments"})
        for list_id, g in per_list.items():
            p = db.row(ctx.conn, "SELECT p.*, s.code FROM lb_payment_lists p JOIN sites s ON s.id=p.site_id WHERE p.id=?", (list_id,))
            out.append({"kind": "Weekly payments to pay", "number": p["number"], "what": "%s, %d payment%s still to mark as paid" % (p["code"], g["n"], "" if g["n"] == 1 else "s"),
                        "who": _name(ctx, p["approved_by"]) or "", "value": float(g["sum"]), "href": _link(p["id"])})
    return out
