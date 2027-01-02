"""Weekly billing of daily-wage vendors from the daily labour reports.

A work order marked "billed weekly" gets no weekly advance. Instead, when the week's payment list is
generated, a bill is made for it from the approved daily labour reports of the period (daily wage and
overtime, at the work order's rates), and the list carries that bill's net payable as its own row. So the
one list made at the end of the week still has every payment that has to go out: advances in one part,
weekly bills in the other.

The bill is an ordinary RA bill (bills.py) with two differences while its list is open:
  * it is submitted, certified and approved by the list's approvals (PM, then Managing Partner), not one by one
  * it needs no measurement sheet as long as it carries only what the daily labour reports say

A bill row put on hold is not approved with the list: its bill goes back to a draft, leaves the list, and
the next week's list picks the same labour up again. Ad hoc advances to such a vendor still work, and the
weekly bill recovers them like any bill does.

This file also gives the week-by-week statement of a work order: labour, bills, advances and what is still
to be paid, one line per payment week.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from .. import core, db
from ..core import Ctx, NotFound
from ..domain.model import RuleError
from . import access as acc
from . import bills, inputs, masters
from . import work_orders as wo_mod
from .rules import bills as br
from .rules import mandays, scope
from .rules import payments as pr
from .rules import wo_state as ws

ZERO = Decimal(0)


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


# ------------------------------------------------------------------ the flag on the work order
def has_manpower(ctx: Ctx, wo: dict) -> bool:
    return any(i["basis"] == ws.NMR for i in wo_mod._items(ctx, wo_mod._revision(ctx, wo)["id"]))


def set_weekly(ctx: Ctx, wo_id, data: dict) -> dict:
    """The PM switches weekly billing on or off for a work order. It takes effect from the next weekly payment list."""
    wo = wo_mod._wo(ctx, wo_id)
    a = acc.load(ctx)
    acc.need(a, scope.WO_SUBMIT, wo["site_id"], "change how a work order is billed")
    if wo["status"] not in (ws.DRAFT, ws.ACTIVE):
        raise RuleError("Only a draft or active work order can be changed. This one is %s." % ws.STATUS_NAMES[wo["status"]].lower())
    on = inputs.flag(data.get("on"))
    if on and not has_manpower(ctx, wo):
        raise RuleError("Weekly billing is for daily-wage labour: this work order has no manpower item to bill from the daily labour reports")
    if bool(wo["weekly_billing"]) != on:
        ctx.conn.execute("UPDATE lb_work_orders SET weekly_billing=?, updated_at=? WHERE id=?", (1 if on else 0, core.now(), wo["id"]))
        core.log(ctx.conn, "lb_wo", wo["id"], ctx.id, "Weekly billing from the daily labour reports switched %s" % ("on" if on else "off"))
        core.emit(ctx, "labour.wo.weekly_billing", "lb_wo", wo["id"], ctx.id, ctx.company_id, number=wo["number"], on=on)
    return wo_mod._detail(ctx, a, wo_mod._wo(ctx, wo["id"]))


def order_ids(ctx: Ctx, site_id: str) -> set:
    return {r["id"] for r in db.rows(ctx.conn, "SELECT id FROM lb_work_orders WHERE site_id=? AND weekly_billing=1", (site_id,))}


# ------------------------------------------------------------------ the bill rows of a weekly payment list
def _bill_quantities(ctx: Ctx, bill_id: str) -> tuple[Decimal, Decimal]:
    md = ot = ZERO
    for r in db.rows(ctx.conn, "SELECT basis, quantity FROM lb_bill_lines WHERE bill_id=? AND part='a'", (bill_id,)):
        if r["basis"] == ws.NMR:
            md += _d(r["quantity"])
        elif r["basis"] == ws.NMR_OT:
            ot += _d(r["quantity"])
    return md, ot


def _sync(ctx: Ctx, row_id: str, bill: dict, hold: bool = False) -> None:
    """Writes the bill's present figures onto its row, so lists and totals that read the row agree with the bill."""
    f = bills._figures(ctx, bill, strict=False)
    md, _ = _bill_quantities(ctx, bill["id"])
    net = max(ZERO, f["net_payable"])
    ctx.conn.execute("UPDATE lb_payment_rows SET man_days=?, recommended_amount=?, actual_amount=? WHERE id=?", (inputs.db_num(md), inputs.db_num(net), inputs.db_num(net), row_id))


def build_rows(ctx: Ctx, pl: dict) -> list[str]:
    """Makes (or brings up to date) the week's bill of every weekly-billed work order of the project and adds a row for each.
    Returns what was left out, with the reason, for the screen to show."""
    end = pl["period_to"]
    today = core.today().isoformat()
    skipped = []
    # a draft made with this list earlier starts again as an ordinary draft; the ones still wanted are linked again below
    ctx.conn.execute("UPDATE lb_bills SET list_id=NULL WHERE list_id=? AND status='draft'", (pl["id"],))
    line_no = db.row(ctx.conn, "SELECT COALESCE(MAX(line_no), 0) n FROM lb_payment_rows WHERE list_id=?", (pl["id"],))["n"]
    orders = db.rows(ctx.conn, """SELECT w.*, v.name vendor FROM lb_work_orders w JOIN lb_vendors v ON v.id=w.vendor_id
                                  WHERE w.site_id=? AND w.weekly_billing=1 AND w.status='active' ORDER BY lower(v.name), w.number""", (pl["site_id"],))
    for wo in orders:
        label = "%s, %s" % (wo["vendor"], wo["number"])
        rev = wo_mod._revision(ctx, wo)
        if rev["expiry_date"] and rev["expiry_date"] < today:
            skipped.append("%s: the work order has expired. Revise it to extend the validity." % label)
            continue
        open_bill = db.row(ctx.conn, "SELECT * FROM lb_bills WHERE wo_id=? AND status<>'approved'", (wo["id"],))
        if open_bill and open_bill["status"] != br.DRAFT:
            skipped.append("%s: bill %s is already waiting for approval on its own" % (label, open_bill["number"]))
            continue
        avail, _, _ = bills._unbilled(ctx, wo["id"], end)
        has = any(v > 0 for v in avail.values())
        if open_bill:
            if open_bill["period_from"] > end:
                continue
            bills.update(ctx, open_bill["id"], {"period_to": end})          # the draft someone started is used, brought up to the list's period
            bill = bills._bill(ctx, open_bill["id"])
            if not has and bills._figures(ctx, bill, strict=False)["gross_amount"] == 0:
                continue
        else:
            if not has or bills._next_period(ctx, wo) > end:
                continue
            bill = bills._bill(ctx, bills.create(ctx, {"wo_id": wo["id"], "period_to": end})["id"])
        ctx.conn.execute("UPDATE lb_bills SET list_id=? WHERE id=?", (pl["id"], bill["id"]))
        line_no += 1
        rid = db.new_id()
        ctx.conn.execute("""INSERT INTO lb_payment_rows(id, list_id, line_no, wo_id, vendor_id, man_days, persons, rate_per_person, recommended_amount, actual_amount, payment_ref, bill_id)
                            VALUES (?,?,?,?,?,0,0,0,0,0,?,?)""", (rid, pl["id"], line_no, wo["id"], wo["vendor_id"], bill["number"], bill["id"]))
        _sync(ctx, rid, bill)
    return skipped


def row_out(ctx: Ctx, pl: dict, r: dict, f: dict) -> dict:
    """A bill row for the list screen: the bill's own computation, live while the list is open."""
    b = db.row(ctx.conn, "SELECT * FROM lb_bills WHERE id=?", (r["bill_id"],))
    if not b:
        fig = {k: ZERO for k in ("gross_amount", "gst_amount", "sd_amount", "tds_amount", "recovery_amount", "debit_amount", "net_payable")}
        md = ot = ZERO
        problem = "The bill of this row is no longer there. Regenerate the list."
    else:
        fig = bills._figures(ctx, b, strict=False)
        md, ot = _bill_quantities(ctx, b["id"])
        problem = fig.get("problem")
    hold = bool(r["hold"])
    net = fig["net_payable"]
    paid = _d(b["paid_amount"]) if b else ZERO
    ps = br.pay_status(net, paid) if b and b["status"] == br.APPROVED else None
    return {"id": r["id"], "kind": "bill", "line_no": r["line_no"], "wo_id": r["wo_id"], "number": f["number"], "vendor_id": r["vendor_id"], "vendor": f["vendor"], "vendor_code": f["vendor_code"],
            "work_head": f["work_head"], "bill_id": r["bill_id"], "bill_number": b["number"] if b else r["payment_ref"], "bill_status": b["status"] if b else None,
            "bill_status_name": br.STATUS_NAMES[b["status"]] if b else None, "period_from": b["period_from"] if b else None, "period_to": b["period_to"] if b else None,
            "man_days": float(md), "ot_hours": float(ot), "gross_amount": float(fig["gross_amount"]), "gst_amount": float(fig["gst_amount"]), "sd_amount": float(fig["sd_amount"]),
            "tds_amount": float(fig["tds_amount"]), "recovery_amount": float(fig["recovery_amount"]), "debit_amount": float(fig["debit_amount"]), "net_payable": float(net),
            "recommended_amount": float(max(ZERO, net)), "actual_amount": float(max(ZERO, net)), "payable": 0.0 if hold else float(max(ZERO, net)),
            "remarks": r["remarks"], "hold": hold, "hold_reason": r["hold_reason"], "payment_ref": b["number"] if b else r["payment_ref"], "problem": problem,
            "pay_status": ps, "pay_status_name": br.PAY_NAMES[ps] if ps else ("On hold" if hold else None), "paid_amount": float(paid) if ps else None,
            "pay_date": b["pay_date"] if b else None, "pay_ref": b["pay_ref"] if b else None}


def _bill_rows(ctx: Ctx, pl: dict) -> list[tuple[dict, dict]]:
    out = []
    for r in db.rows(ctx.conn, "SELECT * FROM lb_payment_rows WHERE list_id=? AND bill_id IS NOT NULL ORDER BY line_no", (pl["id"],)):
        b = db.row(ctx.conn, "SELECT * FROM lb_bills WHERE id=?", (r["bill_id"],))
        if not b:
            raise RuleError("The bill of row %s is no longer there. Regenerate the list." % r["payment_ref"])
        out.append((r, b))
    return out


def _step(what, number: str):
    """Runs one step on a bill and says which bill it was when the step is refused."""
    try:
        return what()
    except RuleError as e:
        raise RuleError("Bill %s: %s" % (number, e))


def on_pm_approve(ctx: Ctx, pl: dict) -> None:
    """The PM's approval of the list is the submission and the certification of its weekly bills."""
    for r, b in _bill_rows(ctx, pl):
        if r["hold"]:
            continue
        if b["status"] == br.DRAFT:
            _step(lambda: bills.submit(ctx, b["id"], via_list=True), b["number"])
            b = bills._bill(ctx, b["id"])
        if b["status"] == br.SUBMITTED:
            _step(lambda: bills.certify(ctx, b["id"], via_list=True), b["number"])
        _sync(ctx, r["id"], bills._bill(ctx, b["id"]))


def on_return(ctx: Ctx, pl: dict, note: str) -> None:
    """The Managing Partner returned the list: its bills are drafts again, to be corrected with it."""
    for r, b in _bill_rows(ctx, pl):
        if b["status"] in (br.SUBMITTED, br.CERTIFIED):
            ctx.conn.execute("UPDATE lb_bills SET status='draft', certified_by=NULL, certified_at=NULL, last_remarks=?, updated_at=? WHERE id=?", (note, core.now(), b["id"]))
            core.log(ctx.conn, "lb_bill", b["id"], ctx.id, "Returned with weekly payment list %s" % pl["number"], note)


def on_final(ctx: Ctx, pl: dict) -> None:
    """Final approval of the list approves its weekly bills. A row on hold is left out: its bill becomes a loose draft for next week."""
    for r, b in _bill_rows(ctx, pl):
        if r["hold"]:
            if b["status"] != br.APPROVED:
                ctx.conn.execute("UPDATE lb_bills SET status='draft', certified_by=NULL, certified_at=NULL, list_id=NULL, last_remarks=?, updated_at=? WHERE id=?",
                                 ("Held in weekly payment list %s: %s" % (pl["number"], r["hold_reason"] or ""), core.now(), b["id"]))
                core.log(ctx.conn, "lb_bill", b["id"], ctx.id, "Held in weekly payment list %s" % pl["number"], r["hold_reason"])
            continue
        if b["status"] == br.DRAFT or b["status"] == br.SUBMITTED:
            raise RuleError("Bill %s was on hold when the project manager approved, so it is not certified. Return the list, or hold the row again." % b["number"])
        if b["status"] == br.CERTIFIED:
            _step(lambda: bills.approve(ctx, b["id"], via_list=True), b["number"])
        _sync(ctx, r["id"], bills._bill(ctx, b["id"]))


def on_discard(ctx: Ctx, pl: dict) -> None:
    """The list is thrown away: bills it made and nobody ever submitted go with it; the others stay as ordinary drafts."""
    for b in db.rows(ctx.conn, "SELECT * FROM lb_bills WHERE list_id=? AND status<>'approved'", (pl["id"],)):
        if b["status"] == br.DRAFT and not b["submitted_at"]:
            for t in ("lb_bill_sheets", "lb_bill_debits", "lb_bill_lines"):
                ctx.conn.execute("DELETE FROM %s WHERE bill_id=?" % t, (b["id"],))
            ctx.conn.execute("DELETE FROM lb_bills WHERE id=?", (b["id"],))
            core.emit(ctx, "labour.bill.deleted", "lb_bill", b["id"], ctx.id, ctx.company_id, number=b["number"], with_list=pl["number"])
        else:
            ctx.conn.execute("UPDATE lb_bills SET status='draft', certified_by=NULL, certified_at=NULL, list_id=NULL, updated_at=? WHERE id=?", (core.now(), b["id"]))


# ------------------------------------------------------------------ the week-by-week statement of a work order
def _week_of(day: dt.date, week_start: str) -> tuple[dt.date, dt.date]:
    first = day - dt.timedelta(days=(day.weekday() - pr.WEEKDAYS.index(week_start)) % 7)
    return first, first + dt.timedelta(days=6)


def statement(ctx: Ctx, wo_id) -> dict:
    """One line per payment week of a work order: labour from the approved daily labour reports, what was billed, what was
    advanced, what has been paid and what is still to be paid."""
    a = acc.load(ctx)
    wo = wo_mod._wo(ctx, wo_id)
    acc.need(a, scope.PAY_VIEW, wo["site_id"], "see the weekly statement")
    week_start = masters.setting(ctx, ctx.company_id, "week_start")
    weeks: dict = {}

    def week(day: str) -> dict:
        first, last = _week_of(dt.date.fromisoformat(day[:10]), week_start)
        return weeks.setdefault(first.isoformat(), {"week_from": first.isoformat(), "week_to": last.isoformat(), "lines": [], "days": set(), "open_days": set(),
                                                    "bills": [], "advances": [], "billed": ZERO, "net": ZERO, "advanced": ZERO, "paid": ZERO, "to_pay": ZERO})

    for r in db.rows(ctx.conn, """SELECT d.day, d.status, l.prw_full, l.prw_half, l.nmr_full, l.nmr_half, l.nmr_ot_hours FROM lb_attendance_entries e
                                  JOIN lb_attendance_days d ON d.id=e.day_id JOIN lb_attendance_lines l ON l.entry_id=e.id WHERE e.wo_id=? ORDER BY d.day""", (wo["id"],)):
        w = week(r["day"])
        if r["status"] == "approved":
            w["lines"].append(r)
            w["days"].add(r["day"])
        else:
            w["open_days"].add(r["day"])
    for b in db.rows(ctx.conn, "SELECT * FROM lb_bills WHERE wo_id=? ORDER BY seq", (wo["id"],)):
        w = week(b["period_to"])
        approved = b["status"] == br.APPROVED
        net = _d(b["net_payable"]) if approved else bills._figures(ctx, b, strict=False)["net_payable"]
        gross = _d(b["gross_amount"]) if approved else bills._figures(ctx, b, strict=False)["gross_amount"]
        paid = _d(b["paid_amount"])
        w["bills"].append({"id": b["id"], "number": b["number"], "status": b["status"], "status_name": br.STATUS_NAMES[b["status"]], "period_from": b["period_from"], "period_to": b["period_to"],
                           "gross_amount": float(gross), "net_payable": float(net), "paid_amount": float(paid)})
        w["billed"] += gross
        if approved:
            w["net"] += net
            w["paid"] += paid
            w["to_pay"] += max(ZERO, net - paid)
    for ad in db.rows(ctx.conn, """SELECT a.*, p.period_to list_end FROM lb_advances a LEFT JOIN lb_payment_lists p ON p.id=a.list_id
                                   WHERE a.wo_id=? AND a.status IN ('approved', 'paid') ORDER BY a.requested_at""", (wo["id"],)):
        at = core.to_ist(ad["decided_at"] or ad["requested_at"])
        w = week(ad["list_end"] or (at.date().isoformat() if at else core.today().isoformat()))
        paid = _d(ad["paid_amount"]) if ad["status"] == "paid" else ZERO
        w["advances"].append({"reference": ad["reference"], "amount": float(ad["amount"]), "paid_amount": float(paid), "status": ad["status"]})
        w["advanced"] += _d(ad["amount"])
        w["paid"] += paid
        if ad["status"] == "approved":
            w["to_pay"] += _d(ad["amount"])
    rows = []
    for key in sorted(weeks, reverse=True):
        w = weeks[key]
        t = mandays.totals(w["lines"]) if w["lines"] else None
        nmr = sum((mandays.man_days(x["nmr_full"], x["nmr_half"]) for x in w["lines"]), ZERO)
        rows.append({"week_from": w["week_from"], "week_to": w["week_to"], "days_approved": len(w["days"]), "days_open": len(w["open_days"]),
                     "man_days": float(t["total"]) if t else 0.0, "nmr_man_days": float(nmr), "ot_hours": float(sum((_d(x["nmr_ot_hours"]) for x in w["lines"]), ZERO)),
                     "bills": w["bills"], "advances": w["advances"], "gross_amount": float(w["billed"]), "net_payable": float(w["net"]), "amount": float(w["advanced"]),
                     "paid_amount": float(w["paid"]), "payables_total": float(w["to_pay"])})
    return {"wo_id": wo["id"], "number": wo["number"], "weekly_billing": bool(wo["weekly_billing"]), "week_start": week_start, "weeks": rows,
            "totals": {"man_days": sum(r["man_days"] for r in rows), "gross_amount": sum(r["gross_amount"] for r in rows), "net_payable": sum(r["net_payable"] for r in rows),
                       "amount": sum(r["amount"] for r in rows), "paid_amount": sum(r["paid_amount"] for r in rows), "payables_total": sum(r["payables_total"] for r in rows)}}
