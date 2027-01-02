"""RA bills and security deposit (requirements section 8).

An RA bill certifies the cumulative work a vendor has done on a work order, values what was added since
the last bill, and nets off security deposit, TDS, advances and debits. The QS or PM prepares it and
submits it, the PM certifies it, the Managing Partner approves it. On approval the bill is locked, the
advances it recovered are marked recovered, its SD retention joins the work order's SD ledger, the
daily-wage entries it billed are locked, and (a final bill) the work order is closed.

  Part A  one line per work order item. Piece rate: the QS types "quantity this bill". Daily wage and
          overtime: filled from the approved daily labour reports not yet billed; it can be reduced
          with a remark, never increased.
  Part B  extra items outside the work order, each with a reason.
  Part C  rate-difference lines from a revision marked "apply to earlier quantity". Not editable.

A draft always shows the rates of the work order version in force, so it picks up a revision approved
while it is a draft. From submission on, a revision cannot be approved until the bill is decided.

"Paid" will come from the Tally import (section 9). Until then Accounts records payments by hand.
The arithmetic and the rules are in rules/bills.py. A Site Engineer has no right to any of this.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

from .. import core, db, storage
from ..core import Ctx, Forbidden, NotFound
from ..domain.model import RuleError
from . import access as acc
from . import attendance as att
from . import inputs, masters, paylog, team, wo_revisions
from . import work_orders as wo_mod
from .rules import bills as br
from .rules import mandays, scope
from .rules import wo_state as ws

ZERO = Decimal(0)
SHEET_TYPES = {".xlsx", ".xls", ".csv", ".pdf"}
MAX_SHEET = (4 if db.SERVERLESS else 50) * 1024 * 1024            # the hosting service refuses larger uploads than 4 MB
MAX_LINES = 60


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def _name(ctx: Ctx, member_id) -> str | None:
    m = ctx.members.get(member_id) if member_id else None
    return m.name if m else None


# ------------------------------------------------------------------ loading
def _bill(ctx: Ctx, bill_id) -> dict:
    b = db.row(ctx.conn, "SELECT * FROM lb_bills WHERE id=? AND company_id=?", (bill_id if isinstance(bill_id, str) else "", ctx.company_id))
    if not b:
        raise NotFound("Bill not found")
    return b


def _wo(ctx: Ctx, wo_id) -> dict:
    wo = db.row(ctx.conn, "SELECT * FROM lb_work_orders WHERE id=? AND company_id=?", (wo_id if isinstance(wo_id, str) else "", ctx.company_id))
    if not wo:
        raise NotFound("Work order not found")
    return wo


def _open_site(ctx: Ctx, site_id: str) -> dict:
    site = att._site(ctx, site_id)
    if team.project_status(site) == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    return site


def _vendor(ctx: Ctx, vendor_id: str) -> dict:
    return db.row(ctx.conn, "SELECT * FROM lb_vendors WHERE id=?", (vendor_id,))


def _key(r: dict) -> tuple:
    return (r["basis"], r["sub_head_id"] or r["labour_category_id"])


def _approved_before(ctx: Ctx, wo_id: str, seq: int | None = None) -> dict:
    """Per work order item, what approved bills before this one carried: quantity and amount (at the rates they were approved at)."""
    out: dict[tuple, dict] = {}
    for r in db.rows(ctx.conn, """SELECT l.basis, l.sub_head_id, l.labour_category_id, l.quantity, l.amount FROM lb_bill_lines l JOIN lb_bills b ON b.id=l.bill_id
                                  WHERE b.wo_id=? AND b.status='approved' AND l.part='a' AND b.seq<?""", (wo_id, seq if seq is not None else 10 ** 9)):
        o = out.setdefault(_key(r), {"quantity": ZERO, "amount": ZERO})
        o["quantity"] += _d(r["quantity"]); o["amount"] += _d(r["amount"])
    return out


def _unbilled(ctx: Ctx, wo_id: str, upto: str) -> tuple[dict, dict, list[str]]:
    """Daily-wage man-days and overtime hours in approved daily labour reports up to a date, not yet billed:
    (per category totals, day-by-day list per category, ids of the entries they come from)."""
    totals: dict[tuple, Decimal] = {}
    days: dict[tuple, list] = {}
    entries = set()
    for r in db.rows(ctx.conn, """SELECT e.id, d.day, e.nmr_purpose, l.labour_category_id, l.nmr_full, l.nmr_half, l.nmr_ot_hours FROM lb_attendance_entries e
                                  JOIN lb_attendance_days d ON d.id=e.day_id JOIN lb_attendance_lines l ON l.entry_id=e.id
                                  WHERE e.wo_id=? AND d.status='approved' AND d.day<=? AND e.locked_by_bill_id IS NULL
                                    AND (l.nmr_full>0 OR l.nmr_half>0 OR l.nmr_ot_hours>0) ORDER BY d.day""", (wo_id, upto)):
        md, ot = mandays.man_days(r["nmr_full"], r["nmr_half"]), _d(r["nmr_ot_hours"])
        for basis, v in ((ws.NMR, md), (ws.NMR_OT, ot)):
            if v > 0:
                k = (basis, r["labour_category_id"])
                totals[k] = totals.get(k, ZERO) + v
                days.setdefault(k, []).append({"day": r["day"], "quantity": float(v), "purpose": r["nmr_purpose"]})
        entries.add(r["id"])
    return totals, days, sorted(entries)


def backup(ctx: Ctx, b: dict) -> dict:
    """The attendance behind the daily-wage and overtime lines of a bill: every approved daily labour report it draws on, day by
    day and category by category, with who entered and who confirmed it. For an approved bill these are the entries the bill
    locked; for a bill still open, the approved entries up to its period end that no bill has taken yet."""
    if b["status"] == br.APPROVED:
        where, args = "e.locked_by_bill_id=?", (b["id"],)
    else:
        where, args = "e.wo_id=? AND d.status='approved' AND d.day<=? AND e.locked_by_bill_id IS NULL", (b["wo_id"], b["period_to"])
    rows, totals = [], {}
    for r in db.rows(ctx.conn, """SELECT d.day, d.site_id, d.revision_no, e.engineer_id, e.confirmed_by, e.nmr_purpose, l.labour_category_id, c.name category,
                                         l.nmr_full, l.nmr_half, l.nmr_ot_hours
                                  FROM lb_attendance_entries e JOIN lb_attendance_days d ON d.id=e.day_id JOIN lb_attendance_lines l ON l.entry_id=e.id
                                  JOIN lb_labour_categories c ON c.id=l.labour_category_id
                                  WHERE %s AND (l.nmr_full>0 OR l.nmr_half>0 OR l.nmr_ot_hours>0) ORDER BY d.day, c.name""" % where, args):
        md, ot = mandays.man_days(r["nmr_full"], r["nmr_half"]), _d(r["nmr_ot_hours"])
        rows.append({"day": r["day"], "site_id": r["site_id"], "revision_no": r["revision_no"], "category": r["category"], "full_day": int(r["nmr_full"] or 0), "half_day": int(r["nmr_half"] or 0),
                     "man_days": float(md), "ot_hours": float(ot), "purpose": r["nmr_purpose"], "entered_by_name": _name(ctx, r["engineer_id"]), "confirmed_by_name": _name(ctx, r["confirmed_by"])})
        t = totals.setdefault(r["category"], {"category": r["category"], "man_days": ZERO, "ot_hours": ZERO, "days": set()})
        t["man_days"] += md; t["ot_hours"] += ot; t["days"].add(r["day"])
    return {"rows": rows, "by_category": [{"category": t["category"], "man_days": float(t["man_days"]), "ot_hours": float(t["ot_hours"]), "days": len(t["days"])} for t in totals.values()],
            "days": len({r["day"] for r in rows}), "man_days": float(sum((t["man_days"] for t in totals.values()), ZERO)), "ot_hours": float(sum((t["ot_hours"] for t in totals.values()), ZERO))}


def advance_outstanding(ctx: Ctx, wo_id: str) -> Decimal:
    r = db.row(ctx.conn, "SELECT COALESCE(SUM(paid_amount), 0) p, COALESCE(SUM(recovered_amount), 0) r FROM lb_advances WHERE wo_id=? AND status='paid'", (wo_id,))
    return _d(r["p"]) - _d(r["r"])


def sd_position(ctx: Ctx, wo_id: str) -> dict:
    """Security deposit of a work order: held from approved bills, released (approved or paid), and what is still held."""
    held = _d(db.row(ctx.conn, "SELECT COALESCE(SUM(sd_amount), 0) s FROM lb_bills WHERE wo_id=? AND status='approved'", (wo_id,))["s"])
    rel = db.row(ctx.conn, """SELECT COALESCE(SUM(CASE WHEN status='paid' THEN paid_amount ELSE amount END), 0) s FROM lb_sd_releases WHERE wo_id=? AND status IN ('approved', 'paid')""", (wo_id,))
    waiting = _d(db.row(ctx.conn, "SELECT COALESCE(SUM(amount), 0) s FROM lb_sd_releases WHERE wo_id=? AND status='requested'", (wo_id,))["s"])
    released = _d(rel["s"])
    return {"sd_held": held, "sd_released": released, "sd_outstanding": held - released, "requested": waiting}


# ------------------------------------------------------------------ building the lines of a draft
def _rebuild(ctx: Ctx, bill: dict) -> None:
    """Parts A and C of a draft, worked out again from the work order as it stands. What the QS typed for a line
    (quantity, remark) is kept where the line still exists. Part B is the QS's own and is left alone."""
    wo = _wo(ctx, bill["wo_id"])
    rev = wo_mod._revision(ctx, wo)
    typed = {_key(r): r for r in db.rows(ctx.conn, "SELECT * FROM lb_bill_lines WHERE bill_id=? AND part='a'", (bill["id"],))}
    avail, _, _ = _unbilled(ctx, wo["id"], bill["period_to"])
    ctx.conn.execute("DELETE FROM lb_bill_lines WHERE bill_id=? AND part IN ('a', 'c')", (bill["id"],))
    order = {ws.PRW: 0, ws.NMR: 1, ws.NMR_OT: 2}
    items = sorted(wo_mod._items(ctx, rev["id"]), key=lambda i: (order[i["basis"]], i["line_no"]))
    for n, i in enumerate(items, 1):
        k, old = _key(i), typed.get(_key(i))
        name = i["sub_head_name"] if i["basis"] == ws.PRW else "%s (%s)" % (i["category_name"], "daily wage" if i["basis"] == ws.NMR else "overtime")
        if i["basis"] == ws.PRW:
            qty, can = (_d(old["quantity"]) if old else ZERO), None
        else:
            can = avail.get(k, ZERO)
            was_reduced = old is not None and old["quantity_available"] is not None and _d(old["quantity"]) < _d(old["quantity_available"])
            qty = min(_d(old["quantity"]), can) if was_reduced else can            # follows the reports unless the QS had reduced it
        rate = _d(i["rate"])
        ctx.conn.execute("""INSERT INTO lb_bill_lines(id, bill_id, part, line_no, basis, sub_head_id, labour_category_id, description, unit, quantity, quantity_available, rate, amount, note)
                            VALUES (?,?,'a',?,?,?,?,?,?,?,?,?,?,?)""",
                         (old["id"] if old else db.new_id(), bill["id"], n, i["basis"], i["sub_head_id"], i["labour_category_id"], name, i["unit"], inputs.db_num(qty),
                          inputs.db_num(can) if can is not None else None, inputs.db_num(rate), inputs.db_num(ws.amount(qty, rate)), old["note"] if old else None))
    before = _approved_before(ctx, wo["id"], bill["seq"])
    for n, rd in enumerate(wo_revisions.rate_differences(ctx, wo["id"]), 1):
        qty = before.get(rd["key"], {"quantity": ZERO})["quantity"]
        diff = rd["new_rate"] - rd["old_rate"]
        if qty == 0:
            continue
        ctx.conn.execute("""INSERT INTO lb_bill_lines(id, bill_id, part, line_no, basis, sub_head_id, labour_category_id, description, unit, quantity, rate, amount, note, from_revision_id)
                            VALUES (?,?,'c',?,?,?,?,?,?,?,?,?,?,?)""",
                         (db.new_id(), bill["id"], n, rd["basis"], rd["sub_head_id"], rd["labour_category_id"], "%s: rate difference, revision R%d" % (rd["name"], rd["revision_no"]), rd["unit"],
                          inputs.db_num(qty), inputs.db_num(diff), inputs.db_num(ws.amount(qty, diff)),
                          "Quantity billed earlier x (Rs. %s - Rs. %s)" % (br.fmt(rd["new_rate"]), br.fmt(rd["old_rate"])), rd["revision_id"]))
    ctx.conn.execute("UPDATE lb_bills SET wo_revision_id=?, updated_at=? WHERE id=?", (rev["id"], core.now(), bill["id"]))


def _figures(ctx: Ctx, bill: dict, strict: bool = True) -> dict:
    """The computation of a bill as it stands. For an approved bill the stored figures are returned as they were."""
    if bill["status"] == br.APPROVED:
        gross, gst, sd, tds, rec, deb, net = (_d(bill[k]) for k in ("gross_amount", "gst_amount", "sd_amount", "tds_amount", "recovery_amount", "debit_amount", "net_payable"))
        return {"gross_amount": gross, "gst_amount": gst, "bill_total": gross + gst, "sd_amount": sd, "tds_amount": tds, "recovery_amount": rec, "recovery_max": rec, "debit_amount": deb,
                "net_payable": net, "recoverable_from_vendor": -net if net < 0 else ZERO, "sd_pct": _d(bill["sd_pct"]), "gst_rate": _d(bill["gst_rate"]), "tds_rate": _d(bill["tds_rate"]),
                "advance_outstanding": None, "problem": None}
    wo = _wo(ctx, bill["wo_id"])
    rev, v = wo_mod._revision(ctx, wo), _vendor(ctx, bill["vendor_id"])
    gross = sum((_d(r["amount"]) for r in db.rows(ctx.conn, "SELECT amount FROM lb_bill_lines WHERE bill_id=?", (bill["id"],))), ZERO)
    debits = sum((_d(r["amount"]) for r in db.rows(ctx.conn, "SELECT amount FROM lb_bill_debits WHERE bill_id=?", (bill["id"],))), ZERO)
    outstanding = advance_outstanding(ctx, wo["id"])
    asked = _d(bill["recovery_asked"]) if bill["recovery_asked"] is not None else None
    args = (gross, v["gst_rate"], bool(v["gst_registered"]), rev["sd_pct"], v["tds_rate"], outstanding)
    problem = None
    try:
        out = br.compute(*args, asked, debits, bool(bill["is_final"]))
    except RuleError as e:
        if strict:
            raise
        problem = str(e)
        try:
            out = br.compute(*args, None, debits, True)
        except RuleError:
            out = br.compute(*args, None, ZERO, True)
    out.update(sd_pct=_d(rev["sd_pct"]), gst_rate=_d(v["gst_rate"]) if v["gst_registered"] else ZERO, tds_rate=_d(v["tds_rate"]), advance_outstanding=outstanding, problem=problem)
    return out


# ------------------------------------------------------------------ starting a bill
def _next_period(ctx: Ctx, wo: dict) -> str:
    last = db.row(ctx.conn, "SELECT MAX(period_to) d FROM lb_bills WHERE wo_id=?", (wo["id"],))["d"]
    if last:
        return (dt.date.fromisoformat(last) + dt.timedelta(days=1)).isoformat()
    return wo["start_date"] or wo["wo_date"] or core.today().isoformat()


def _check_can_bill(ctx: Ctx, wo: dict) -> dict:
    if wo["status"] != ws.ACTIVE:
        raise RuleError("A bill is raised only on an active work order. This one is %s." % ws.STATUS_NAMES[wo["status"]].lower())
    rev = wo_mod._revision(ctx, wo)
    if rev["expiry_date"] and core.today().isoformat() > rev["expiry_date"]:
        raise RuleError("This work order expired on %s. Revise it to extend the validity before raising a bill." % inputs.nice_date(rev["expiry_date"]))
    open_bill = db.row(ctx.conn, "SELECT number FROM lb_bills WHERE wo_id=? AND status<>'approved'", (wo["id"],))
    if open_bill:
        raise RuleError("%s is not approved yet. Only one bill of a work order can be open at a time." % open_bill["number"])
    return rev


def _check_period(start: str, end: str) -> None:
    today = core.today().isoformat()
    if start > today:
        raise RuleError("The last bill of this work order runs up to %s. The next bill can be started from %s." % (inputs.nice_date(_day_before(start)), inputs.nice_date(start)))
    if end < start or end > today:
        raise RuleError("The period must end between %s and today" % inputs.nice_date(start))


def _day_before(day: str) -> str:
    return (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()


def _doc_date(value) -> str:
    doc = att.parse_day(value, "Bill date")
    if doc > core.today():
        raise RuleError("The bill date cannot be in the future")
    return doc.isoformat()


def _check_final(ctx: Ctx, wo: dict) -> None:
    """A final bill closes the work order, so nothing may still be on its way to the vendor: an advance asked for or approved
    but not yet marked as paid would be paid after the last recovery and never come back."""
    adv = db.row(ctx.conn, "SELECT reference, status FROM lb_advances WHERE wo_id=? AND status IN ('requested', 'approved') ORDER BY requested_at LIMIT 1", (wo["id"],))
    if adv:
        raise RuleError("Advance %s on this work order is %s. Accounts marks it as paid (it is then recovered in this bill), or it is rejected, before the final bill goes forward."
                        % (adv["reference"], "waiting for approval" if adv["status"] == "requested" else "approved but not yet paid"))
    row = db.row(ctx.conn, """SELECT p.number FROM lb_payment_rows r JOIN lb_payment_lists p ON p.id=r.list_id
                              WHERE r.wo_id=? AND p.status<>'approved' AND r.hold=0 AND r.actual_amount>0 LIMIT 1""", (wo["id"],))
    if row:
        raise RuleError("Weekly payment list %s has a payment for this work order and is not finally approved yet. Finish or discard that list before the final bill goes forward." % row["number"])


def start_info(ctx: Ctx, wo_id) -> dict:
    """What the "new bill" dialog shows for a work order: the next number and period, or why no bill can be raised."""
    a = acc.load(ctx)
    wo = _wo(ctx, wo_id)
    acc.need(a, scope.PAY_VIEW, wo["site_id"], "see RA bills")
    out = {"wo_id": wo["id"], "number": wo["number"], "can_create": False, "reason": None, "period_from": None, "next_number": None}
    try:
        _check_can_bill(ctx, wo)
    except RuleError as e:
        out["reason"] = str(e)
        return out
    seq = (db.row(ctx.conn, "SELECT MAX(seq) n FROM lb_bills WHERE wo_id=?", (wo["id"],))["n"] or 0) + 1
    out.update(can_create=a.can(scope.BILL_PREPARE, wo["site_id"]), period_from=_next_period(ctx, wo), next_number="%s/RAB-%d" % (wo["number"], seq), today=core.today().isoformat())
    return out


def create(ctx: Ctx, data: dict) -> dict:
    """Starts the next RA bill of a work order, with its lines filled from the work order and the daily labour reports."""
    a = acc.load(ctx)
    wo = _wo(ctx, data.get("wo_id"))
    acc.need(a, scope.BILL_PREPARE, wo["site_id"], "prepare RA bills")
    _open_site(ctx, wo["site_id"])
    _check_can_bill(ctx, wo)
    start = _next_period(ctx, wo)
    end = att.parse_day(data.get("period_to") or core.today().isoformat(), "Period to").isoformat()
    _check_period(start, end)
    doc = _doc_date(data.get("doc_date") or core.today().isoformat())
    seq = (db.row(ctx.conn, "SELECT MAX(seq) n FROM lb_bills WHERE wo_id=?", (wo["id"],))["n"] or 0) + 1
    bid, now = db.new_id(), core.now()
    number = "%s/RAB-%d" % (wo["number"], seq)
    ctx.conn.execute("""INSERT INTO lb_bills(id, company_id, site_id, wo_id, vendor_id, seq, number, doc_date, period_from, period_to, is_final, created_by, created_at, updated_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (bid, ctx.company_id, wo["site_id"], wo["id"], wo["vendor_id"], seq, number, doc, start, end, 1 if inputs.flag(data.get("is_final")) else 0, ctx.id, now, now))
    _rebuild(ctx, _bill(ctx, bid))
    core.log(ctx.conn, "lb_bill", bid, ctx.id, "Bill started", "%s to %s" % (inputs.nice_date(start), inputs.nice_date(end)))
    core.emit(ctx, "labour.bill.started", "lb_bill", bid, ctx.id, ctx.company_id, number=number, wo_id=wo["id"])
    return get_bill(ctx, bid)


def open_list(ctx: Ctx, b: dict) -> dict | None:
    """The weekly payment list this bill was made with, while that list is not finally approved. Such a bill is
    submitted, certified and approved by the list's own approvals, never one by one."""
    if not b.get("list_id"):
        return None
    pl = db.row(ctx.conn, "SELECT id, number, status FROM lb_payment_lists WHERE id=?", (b["list_id"],))
    return pl if pl and pl["status"] != "approved" else None


def _not_with_a_list(ctx: Ctx, b: dict, via_list: bool) -> None:
    pl = None if via_list else open_list(ctx, b)
    if pl:
        raise RuleError("This bill is part of weekly payment list %s and is approved with it. Open the list." % pl["number"])


def is_dlr_only(ctx: Ctx, b: dict, wo: dict) -> bool:
    """A bill of a weekly-billed work order that carries nothing measured: only daily wage and overtime from the daily labour
    reports (and debits). The reports are its measurement, so no measurement sheet is asked for."""
    if not wo.get("weekly_billing"):
        return False
    return not db.row(ctx.conn, "SELECT 1 FROM lb_bill_lines WHERE bill_id=? AND quantity<>0 AND (part IN ('b', 'c') OR basis='prw') LIMIT 1", (b["id"],))


def _editable(ctx: Ctx, bill_id, what: str = "change this bill") -> tuple[scope.Access, dict]:
    b = _bill(ctx, bill_id)
    a = acc.load(ctx)
    acc.need(a, scope.BILL_PREPARE, b["site_id"], what)
    _open_site(ctx, b["site_id"])
    if b["status"] != br.DRAFT:
        raise RuleError("An approved bill is never edited. Correct the error in the next bill." if b["status"] == br.APPROVED
                        else "This bill has been submitted. It can be changed only if it is returned.")
    return a, b


def update(ctx: Ctx, bill_id, data: dict) -> dict:
    """Saves what the QS fills: header, quantities of Part A, the extra items, the debits and the advance recovery."""
    a, b = _editable(ctx, bill_id)
    wo = _wo(ctx, b["wo_id"])
    end = att.parse_day(data["period_to"], "Period to").isoformat() if data.get("period_to") else b["period_to"]
    _check_period(b["period_from"], end)
    doc = _doc_date(data["doc_date"]) if data.get("doc_date") else b["doc_date"]
    inv_no = inputs.text(data["vendor_invoice_no"] if "vendor_invoice_no" in data else b["vendor_invoice_no"], "Vendor invoice number", 60)
    inv_date = inputs.date(data["vendor_invoice_date"] if "vendor_invoice_date" in data else b["vendor_invoice_date"], "Vendor invoice date")
    final = inputs.flag(data["is_final"]) if "is_final" in data else bool(b["is_final"])
    remarks = inputs.text(data["remarks"] if "remarks" in data else b["remarks"], "Remarks", 1000)
    asked = b["recovery_asked"]
    if "recovery_asked" in data:
        asked = None if data["recovery_asked"] in (None, "") else inputs.db_num(inputs.money(data["recovery_asked"], "Advance recovery"))
    ctx.conn.execute("""UPDATE lb_bills SET period_to=?, doc_date=?, vendor_invoice_no=?, vendor_invoice_date=?, is_final=?, remarks=?, recovery_asked=?, updated_at=? WHERE id=?""",
                     (end, doc, inv_no, inv_date, 1 if final else 0, remarks, asked, core.now(), b["id"]))
    b = _bill(ctx, b["id"])
    _rebuild(ctx, b)                                              # period or work order may have changed what the lines are
    lines = {r["id"]: r for r in db.rows(ctx.conn, "SELECT * FROM lb_bill_lines WHERE bill_id=? AND part='a'", (b["id"],))}
    by_key = {_key(r): r for r in lines.values()}
    before = _approved_before(ctx, wo["id"], b["seq"])
    wo_qty = {wo_revisions._key(i): _d(i["quantity"]) for i in wo_mod._items(ctx, wo_mod._revision(ctx, wo)["id"])}
    tol = masters.setting(ctx, ctx.company_id, "billing_tolerance_pct")
    for raw in core.rows_in(data.get("lines"), "bill lines", MAX_LINES) if "lines" in data else []:
        line = lines.get(raw.get("id")) or by_key.get((raw.get("basis"), raw.get("sub_head_id") or raw.get("labour_category_id")))
        if not line:
            raise RuleError("A line of this bill is no longer on the work order. Reload the page.")
        qty = inputs.quantity(abs_ok(raw.get("quantity")), "Quantity") if line["basis"] != ws.PRW else signed_quantity(raw.get("quantity"))
        note = inputs.text(raw.get("note"), "Remark", 300)
        if line["basis"] == ws.PRW:
            br.check_prw_quantity(line["description"], before.get(_key(line), {"quantity": ZERO})["quantity"], qty, wo_qty.get(_key(line), ZERO), tol)
        else:
            br.check_nmr_quantity(line["description"], qty, _d(line["quantity_available"]), note)
        ctx.conn.execute("UPDATE lb_bill_lines SET quantity=?, amount=?, note=? WHERE id=?", (inputs.db_num(qty), inputs.db_num(ws.amount(qty, _d(line["rate"]))), note, line["id"]))
    if "extras" in data:
        ctx.conn.execute("DELETE FROM lb_bill_lines WHERE bill_id=? AND part='b'", (b["id"],))
        for n, raw in enumerate(core.rows_in(data.get("extras"), "extra items", MAX_LINES), 1):
            try:
                desc = inputs.text(raw.get("description"), "Description", 300, required=True)
                unit = inputs.text(raw.get("unit"), "Unit", 30, required=True)
                qty, rate = inputs.quantity(raw.get("quantity"), "Quantity"), inputs.money(raw.get("rate"), "Rate")
                if qty <= 0 or rate <= 0:
                    raise RuleError("quantity and rate must be more than zero")
                reason = inputs.text(raw.get("note"), "Reason", 300, required=True)
            except RuleError as e:
                raise RuleError("Extra item %d: %s" % (n, e))
            ctx.conn.execute("""INSERT INTO lb_bill_lines(id, bill_id, part, line_no, description, unit, quantity, rate, amount, note) VALUES (?,?,'b',?,?,?,?,?,?,?)""",
                             (db.new_id(), b["id"], n, desc, unit, inputs.db_num(qty), inputs.db_num(rate), inputs.db_num(ws.amount(qty, rate)), reason))
    if "debits" in data:
        ctx.conn.execute("DELETE FROM lb_bill_debits WHERE bill_id=?", (b["id"],))
        for n, raw in enumerate(core.rows_in(data.get("debits"), "debit lines", MAX_LINES), 1):
            try:
                cat = inputs.choice(raw.get("category"), br.DEBIT_CATEGORIES, "debit category")
                amount = inputs.money(raw.get("amount"), "Amount")
                if amount <= 0:
                    raise RuleError("the amount must be more than zero")
                note = inputs.text(raw.get("note"), "Remark", 300, required=True)
            except RuleError as e:
                raise RuleError("Debit %d: %s" % (n, e))
            ctx.conn.execute("INSERT INTO lb_bill_debits(id, bill_id, line_no, category, amount, note) VALUES (?,?,?,?,?,?)", (db.new_id(), b["id"], n, cat, inputs.db_num(amount), note))
    _figures(ctx, _bill(ctx, b["id"]))                             # refuses a recovery that is more than allowed
    return get_bill(ctx, b["id"])


def abs_ok(v):
    return 0 if v in (None, "") else v


def signed_quantity(v) -> Decimal:
    """A piece rate quantity may be negative, to correct earlier over-measurement."""
    if v in (None, ""):
        return ZERO
    if isinstance(v, bool) or not isinstance(v, (int, float, str, Decimal)):
        raise RuleError("Quantity must be a number")
    d = core.num(v, "Quantity")
    if abs(d) > inputs.MAX_QUANTITY:
        raise RuleError("Quantity is too large")
    return d.quantize(Decimal("0.001"))


def delete_draft(ctx: Ctx, bill_id) -> dict:
    """Removes a draft that was never submitted. Its measurement sheets go with it."""
    a, b = _editable(ctx, bill_id, "delete a draft bill")
    _not_with_a_list(ctx, b, False)
    if b["submitted_at"]:
        raise RuleError("This bill was submitted once, so it is kept. Correct it and submit it again.")
    for s in db.rows(ctx.conn, "SELECT stored_name FROM lb_bill_sheets WHERE bill_id=?", (b["id"],)):
        try:
            storage.delete(s["stored_name"])
        except Exception:
            pass
    for t in ("lb_bill_sheets", "lb_bill_debits", "lb_bill_lines"):
        ctx.conn.execute("DELETE FROM %s WHERE bill_id=?" % t, (b["id"],))
    ctx.conn.execute("DELETE FROM lb_bills WHERE id=?", (b["id"],))
    core.emit(ctx, "labour.bill.deleted", "lb_bill", b["id"], ctx.id, ctx.company_id, number=b["number"])
    return {"ok": True}


# ------------------------------------------------------------------ the measurement book
def add_sheet(ctx: Ctx, bill_id, title, filename: str, blob: bytes) -> dict:
    """Attaches a measurement sheet. A sheet is never replaced: the same title again becomes its next version."""
    a, b = _editable(ctx, bill_id, "attach measurement sheets")
    ext = Path(filename or "").suffix.lower()
    if ext not in SHEET_TYPES:
        raise RuleError("A measurement sheet is an Excel, CSV or PDF file")
    if not blob:
        raise RuleError("The file is empty")
    if len(blob) > MAX_SHEET:
        raise RuleError("The file is larger than %d MB" % (MAX_SHEET // (1024 * 1024)))
    title = inputs.text(title, "Sheet name", 80) or "Measurement sheet"
    version = (db.row(ctx.conn, "SELECT MAX(version) n FROM lb_bill_sheets WHERE bill_id=? AND lower(title)=lower(?)", (b["id"], title))["n"] or 0) + 1
    sid = db.new_id()
    stored = "lb-mb-%s%s" % (sid, ext)
    try:
        storage.put(stored, blob)
    except Exception:
        raise RuleError("The file could not be saved. Try again.")
    ctx.conn.execute("INSERT INTO lb_bill_sheets(id, bill_id, title, version, filename, stored_name, size_bytes, uploaded_by, uploaded_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (sid, b["id"], title, version, core.clean(Path(filename).name)[:200], stored, len(blob), ctx.id, core.now()))
    core.emit(ctx, "labour.bill.sheet_added", "lb_bill", b["id"], ctx.id, ctx.company_id, number=b["number"], title=title, version=version)
    return get_bill(ctx, b["id"])


def sheet_file(ctx: Ctx, sheet_id) -> tuple[bytes, str]:
    s = db.row(ctx.conn, "SELECT s.*, b.site_id, b.company_id FROM lb_bill_sheets s JOIN lb_bills b ON b.id=s.bill_id WHERE s.id=? AND b.company_id=?",
               (sheet_id if isinstance(sheet_id, str) else "", ctx.company_id))
    if not s:
        raise NotFound("Sheet not found")
    acc.need(acc.load(ctx), scope.PAY_VIEW, s["site_id"], "see RA bills")
    blob = None
    try:
        blob = storage.get(s["stored_name"])
    except Exception:
        pass
    if blob is None:
        raise NotFound("The file is no longer in the file store")
    return blob, s["filename"]


def _sheets(ctx: Ctx, bill_id: str) -> list[dict]:
    rows = db.rows(ctx.conn, "SELECT * FROM lb_bill_sheets WHERE bill_id=? ORDER BY lower(title), version DESC", (bill_id,))
    latest = {}
    for r in rows:
        latest.setdefault(r["title"].lower(), r["version"])
    return [{"id": r["id"], "title": r["title"], "version": r["version"], "filename": r["filename"], "size_bytes": r["size_bytes"], "current": latest[r["title"].lower()] == r["version"],
             "uploaded_by_name": _name(ctx, r["uploaded_by"]), "uploaded_at": r["uploaded_at"]} for r in rows]


# ------------------------------------------------------------------ the approval steps
def _link(bill_id: str) -> str:
    return "#/labour/bills/" + bill_id


def _team(ctx: Ctx, site_id: str, roles: tuple) -> list[str]:
    return [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id, role FROM lb_project_members WHERE site_id=? AND active=1", (site_id,)) if r["role"] in roles]


def _global(ctx: Ctx, role: str) -> list[str]:
    return [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_global_roles WHERE company_id=? AND role=?", (ctx.company_id, role))]


def _check_complete(ctx: Ctx, b: dict) -> dict:
    wo = _wo(ctx, b["wo_id"])
    if wo["status"] != ws.ACTIVE:
        raise RuleError("The work order is %s, so this bill cannot go forward" % ws.STATUS_NAMES[wo["status"]].lower())
    v = _vendor(ctx, b["vendor_id"])
    if v["gst_registered"] and not (b["vendor_invoice_no"] and b["vendor_invoice_date"]):
        raise RuleError("%s is GST registered: the vendor's invoice number and date are required" % v["name"])
    if not is_dlr_only(ctx, b, wo) and not db.row(ctx.conn, "SELECT 1 FROM lb_bill_sheets WHERE bill_id=? LIMIT 1", (b["id"],)):
        raise RuleError("Attach the measurement book: at least one sheet is needed")
    if b["is_final"]:
        _check_final(ctx, wo)
    lines = db.rows(ctx.conn, "SELECT * FROM lb_bill_lines WHERE bill_id=?", (b["id"],))
    if not any(_d(r["quantity"]) != 0 for r in lines) and not b["is_final"]:
        raise RuleError("This bill has no quantity in it")
    before = _approved_before(ctx, wo["id"], b["seq"])
    wo_qty = {wo_revisions._key(i): _d(i["quantity"]) for i in wo_mod._items(ctx, wo_mod._revision(ctx, wo)["id"])}
    tol = masters.setting(ctx, ctx.company_id, "billing_tolerance_pct")
    avail, _, _ = _unbilled(ctx, wo["id"], b["period_to"])
    for r in lines:
        if r["part"] != "a":
            continue
        if r["basis"] == ws.PRW:
            br.check_prw_quantity(r["description"], before.get(_key(r), {"quantity": ZERO})["quantity"], _d(r["quantity"]), wo_qty.get(_key(r), ZERO), tol)
        else:
            now_there, qty = avail.get(_key(r), ZERO), _d(r["quantity"])
            then = _d(r["quantity_available"]) if r["quantity_available"] is not None else now_there
            if b["status"] != br.DRAFT and now_there != then and (qty > now_there or (qty < now_there and not r["note"])):
                raise RuleError("%s: the approved daily labour changed after this bill was submitted (%s then, %s now). Return the bill and submit it again."
                                % (r["description"], br.q(then), br.q(now_there)))
            br.check_nmr_quantity(r["description"], qty, now_there, r["note"])
            previous = before.get(_key(r), {"quantity": ZERO})["quantity"]
            if _d(r["quantity"]) > 0 and previous + _d(r["quantity"]) > wo_qty.get(_key(r), ZERO) * (Decimal(100) + Decimal(str(tol or 0))) / Decimal(100):
                raise RuleError("%s: more than the work order's estimated quantity would be billed. Revise the work order first." % r["description"])
    return _figures(ctx, b)


def submit(ctx: Ctx, bill_id, via_list: bool = False) -> dict:
    a, b = _editable(ctx, bill_id, "submit RA bills")
    _not_with_a_list(ctx, b, via_list)
    _rebuild(ctx, b)
    b = _bill(ctx, b["id"])
    f = _check_complete(ctx, b)
    now = core.now()
    ctx.conn.execute("UPDATE lb_bills SET status='submitted', submitted_by=?, submitted_at=?, last_remarks=NULL, updated_at=? WHERE id=?", (ctx.id, now, now, b["id"]))
    core.log(ctx.conn, "lb_bill", b["id"], ctx.id, "Submitted", "Net payable Rs. %s" % br.fmt(f["net_payable"]))
    core.emit(ctx, "labour.bill.submitted", "lb_bill", b["id"], ctx.id, ctx.company_id, number=b["number"], net_payable=float(f["net_payable"]))
    core.notify(ctx.conn, _team(ctx, b["site_id"], ("pm",)), "RA bill %s is waiting for you to certify" % b["number"], _link(b["id"]), skip=None)
    return get_bill(ctx, b["id"])


def certify(ctx: Ctx, bill_id, via_list: bool = False) -> dict:
    b = _bill(ctx, bill_id)
    _not_with_a_list(ctx, b, via_list)
    acc.need(acc.load(ctx), scope.BILL_CERTIFY, b["site_id"], "certify RA bills")
    _open_site(ctx, b["site_id"])
    if b["status"] != br.SUBMITTED:
        raise RuleError("This bill is not waiting to be certified")
    _check_complete(ctx, b)
    now = core.now()
    ctx.conn.execute("UPDATE lb_bills SET status='certified', certified_by=?, certified_at=?, updated_at=? WHERE id=?", (ctx.id, now, now, b["id"]))
    core.log(ctx.conn, "lb_bill", b["id"], ctx.id, "Certified by the project manager")
    core.emit(ctx, "labour.bill.certified", "lb_bill", b["id"], ctx.id, ctx.company_id, number=b["number"])
    core.notify(ctx.conn, _global(ctx, scope.MANAGING_PARTNER), "RA bill %s is waiting for your approval" % b["number"], _link(b["id"]), skip=ctx.id)
    return get_bill(ctx, b["id"])


def send_back(ctx: Ctx, bill_id, remarks) -> dict:
    """The PM (at "submitted") or the Managing Partner (at "certified") returns the bill to the QS with a comment."""
    b = _bill(ctx, bill_id)
    _not_with_a_list(ctx, b, False)
    a = acc.load(ctx)
    acc.need(a, scope.PAY_VIEW, b["site_id"], "see RA bills")
    ok = (b["status"] == br.SUBMITTED and a.can(scope.BILL_CERTIFY, b["site_id"])) or (b["status"] == br.CERTIFIED and a.can(scope.PAY_FINAL, b["site_id"]))
    if b["status"] not in (br.SUBMITTED, br.CERTIFIED):
        raise RuleError("Only a bill waiting for a decision can be returned")
    if not ok:
        raise Forbidden("This bill is not yours to return at this step")
    _open_site(ctx, b["site_id"])
    note = inputs.text(remarks, "A comment saying what to change", 500, required=True)
    ctx.conn.execute("UPDATE lb_bills SET status='draft', certified_by=NULL, certified_at=NULL, last_remarks=?, updated_at=? WHERE id=?", (note, core.now(), b["id"]))
    core.log(ctx.conn, "lb_bill", b["id"], ctx.id, "Returned", note)
    core.emit(ctx, "labour.bill.returned", "lb_bill", b["id"], ctx.id, ctx.company_id, number=b["number"], remarks=note)
    core.notify(ctx.conn, [b["created_by"], b["submitted_by"]], "RA bill %s was returned: %s" % (b["number"], note[:120]), _link(b["id"]), skip=ctx.id)
    return get_bill(ctx, b["id"])


def approve(ctx: Ctx, bill_id, via_list: bool = False) -> dict:
    """Final approval. The figures are fixed, advances are recovered, SD is retained, billed daily-wage entries are locked."""
    b = _bill(ctx, bill_id)
    _not_with_a_list(ctx, b, via_list)
    acc.need(acc.load(ctx), scope.PAY_FINAL, b["site_id"], "approve RA bills")
    _open_site(ctx, b["site_id"])
    if b["status"] != br.CERTIFIED:
        raise RuleError("This bill is already approved" if b["status"] == br.APPROVED else "The project manager certifies this bill first")
    f = _check_complete(ctx, b)
    now = core.now()
    left = f["recovery_amount"]
    for adv in db.rows(ctx.conn, "SELECT * FROM lb_advances WHERE wo_id=? AND status='paid' ORDER BY pay_date, requested_at, reference", (b["wo_id"],)):
        if left <= 0:
            break
        take = min(left, _d(adv["paid_amount"]) - _d(adv["recovered_amount"]))
        if take <= 0:
            continue
        ctx.conn.execute("UPDATE lb_advances SET recovered_amount=? WHERE id=?", (inputs.db_num(_d(adv["recovered_amount"]) + take), adv["id"]))
        ctx.conn.execute("INSERT INTO lb_bill_recoveries(id, bill_id, advance_id, amount) VALUES (?,?,?,?)", (db.new_id(), b["id"], adv["id"], inputs.db_num(take)))
        left -= take
    _, _, entries = _unbilled(ctx, b["wo_id"], b["period_to"])
    for eid in entries:
        ctx.conn.execute("UPDATE lb_attendance_entries SET locked_by_bill_id=? WHERE id=?", (b["id"], eid))
    ctx.conn.execute("""UPDATE lb_bills SET status='approved', approved_by=?, approved_at=?, sd_pct=?, gst_rate=?, tds_rate=?, gross_amount=?, gst_amount=?, sd_amount=?, tds_amount=?,
                        recovery_amount=?, debit_amount=?, net_payable=?, updated_at=? WHERE id=?""",
                     (ctx.id, now, inputs.db_num(f["sd_pct"]), inputs.db_num(f["gst_rate"]), inputs.db_num(f["tds_rate"]), inputs.db_num(f["gross_amount"]), inputs.db_num(f["gst_amount"]),
                      inputs.db_num(f["sd_amount"]), inputs.db_num(f["tds_amount"]), inputs.db_num(f["recovery_amount"]), inputs.db_num(f["debit_amount"]), inputs.db_num(f["net_payable"]), now, b["id"]))
    core.log(ctx.conn, "lb_bill", b["id"], ctx.id, "Approved", "Net payable Rs. %s" % br.fmt(f["net_payable"]))
    core.emit(ctx, "labour.bill.approved", "lb_bill", b["id"], ctx.id, ctx.company_id, number=b["number"], gross=float(f["gross_amount"]), net_payable=float(f["net_payable"]),
              recovered=float(f["recovery_amount"]), sd=float(f["sd_amount"]), final=bool(b["is_final"]))
    if b["is_final"]:
        ctx.conn.execute("UPDATE lb_work_orders SET status='closed', updated_at=? WHERE id=?", (now, b["wo_id"]))
        core.log(ctx.conn, "lb_wo", b["wo_id"], ctx.id, "Closed by final bill %s" % b["number"])
    core.notify(ctx.conn, _global(ctx, scope.ACCOUNTS) + [b["created_by"], b["certified_by"]], "RA bill %s is approved: net payable Rs. %s" % (b["number"], br.fmt(f["net_payable"])),
                _link(b["id"]), skip=ctx.id)
    return get_bill(ctx, b["id"])


def _not_before(day: dt.date, stamp, what: str) -> None:
    """A payment cannot be dated before the day it was approved (the stored time is UTC; the date compared is India's)."""
    at = core.to_ist(stamp)
    if at and day < at.date():
        raise RuleError("The payment date cannot be before %s (%s)" % (what, inputs.nice_date(at.date().isoformat())))


def mark_paid(ctx: Ctx, bill_id, data: dict) -> dict:
    """Accounts records a payment against an approved bill. Several payments add up: part paid, then paid."""
    b = _bill(ctx, bill_id)
    acc.need(acc.load(ctx), scope.PAY_MARK_PAID, b["site_id"], "record a bill payment")
    if b["status"] != br.APPROVED:
        raise RuleError("Only an approved bill is paid")
    net, paid = _d(b["net_payable"]), _d(b["paid_amount"])
    if net - paid <= 0:
        raise RuleError("Nothing is left to pay on this bill")
    day = att.parse_day(data.get("pay_date"), "Payment date")
    if day > core.today():
        raise RuleError("The payment date cannot be in the future")
    _not_before(day, b["approved_at"], "the bill was approved")
    ref = inputs.text(data.get("pay_ref"), "Payment reference", 120, required=True)
    amount = inputs.money(data.get("paid_amount"), "Amount paid") if data.get("paid_amount") not in (None, "") else net - paid
    if amount <= 0 or amount > net - paid:
        raise RuleError("The amount paid must be more than zero and not more than the Rs. %s still to be paid" % br.fmt(net - paid))
    ctx.conn.execute("UPDATE lb_bills SET paid_amount=?, pay_date=?, pay_ref=?, pay_marked_by=?, pay_marked_at=? WHERE id=?",
                     (inputs.db_num(paid + amount), day.isoformat(), ref, ctx.id, core.now(), b["id"]))
    paylog.screen_payment(ctx, paylog.BILL, b, b["number"], amount, day.isoformat(), ref)
    core.log(ctx.conn, "lb_bill", b["id"], ctx.id, "Payment recorded", "Rs. %s on %s, %s" % (br.fmt(amount), inputs.nice_date(day.isoformat()), ref))
    core.emit(ctx, "labour.bill.paid", "lb_bill", b["id"], ctx.id, ctx.company_id, number=b["number"], paid=float(amount), pay_date=day.isoformat(), pay_ref=ref)
    return get_bill(ctx, b["id"])


# ------------------------------------------------------------------ reading
def _summary(ctx: Ctx, b: dict, f: dict | None = None) -> dict:
    wo = _wo(ctx, b["wo_id"])
    v = _vendor(ctx, b["vendor_id"])
    site = db.row(ctx.conn, "SELECT code, name FROM sites WHERE id=?", (b["site_id"],))
    f = f or _figures(ctx, b, strict=False)
    net, paid = f["net_payable"], _d(b["paid_amount"])
    ps = br.pay_status(net, paid) if b["status"] == br.APPROVED else None
    return {"id": b["id"], "number": b["number"], "seq": b["seq"], "wo_id": wo["id"], "wo_number": wo["number"], "site_id": b["site_id"], "project_code": site["code"], "project_name": site["name"],
            "vendor_id": v["id"], "vendor": v["name"], "vendor_code": v["code"], "doc_date": b["doc_date"], "period_from": b["period_from"], "period_to": b["period_to"],
            "is_final": bool(b["is_final"]), "status": b["status"], "status_name": br.STATUS_NAMES[b["status"]], "gross_amount": float(f["gross_amount"]), "net_payable": float(net),
            "paid_amount": float(paid), "pay_status": ps, "pay_status_name": br.PAY_NAMES[ps] if ps else None, "pay_date": b["pay_date"], "pay_ref": b["pay_ref"],
            "created_by_name": _name(ctx, b["created_by"]), "updated_at": b["updated_at"]}


def get_bill(ctx: Ctx, bill_id) -> dict:
    a = acc.load(ctx)
    b = _bill(ctx, bill_id)
    acc.need(a, scope.PAY_VIEW, b["site_id"], "see RA bills")
    wo = _wo(ctx, b["wo_id"])
    f = _figures(ctx, b, strict=False)
    out = _summary(ctx, b, f)
    before = _approved_before(ctx, wo["id"], b["seq"])
    wo_qty = {wo_revisions._key(i): _d(i["quantity"]) for i in wo_mod._items(ctx, b["wo_revision_id"] or wo_mod._revision(ctx, wo)["id"])}
    _, day_lists, _ = _unbilled(ctx, wo["id"], b["period_to"]) if b["status"] != br.APPROVED else ({}, {}, [])
    parts = {"a": [], "b": [], "c": []}
    for r in db.rows(ctx.conn, "SELECT * FROM lb_bill_lines WHERE bill_id=? ORDER BY part, line_no", (b["id"],)):
        line = {"id": r["id"], "basis": r["basis"], "sub_head_id": r["sub_head_id"], "labour_category_id": r["labour_category_id"], "description": r["description"], "unit": r["unit"],
                "quantity": float(r["quantity"]), "rate": float(r["rate"]), "amount": float(r["amount"]), "note": r["note"]}
        if r["part"] == "a":
            p = before.get(_key(r), {"quantity": ZERO, "amount": ZERO})
            total = wo_qty.get(_key(r))
            line.update(wo_quantity=float(total) if total is not None else None, previous_quantity=float(p["quantity"]), cumulative_quantity=float(p["quantity"] + _d(r["quantity"])),
                        balance_quantity=float(total - p["quantity"] - _d(r["quantity"])) if total is not None else None, previous_amount=float(p["amount"]),
                        cumulative_amount=float(p["amount"] + _d(r["amount"])), quantity_available=float(r["quantity_available"]) if r["quantity_available"] is not None else None,
                        typed=r["basis"] == ws.PRW, days=day_lists.get(_key(r), []))
        parts[r["part"]].append(line)
    out["lines"], out["extras"], out["rate_differences"] = parts["a"], parts["b"], parts["c"]
    out["debits"] = [{"category": r["category"], "category_name": br.DEBIT_CATEGORIES[r["category"]], "amount": float(r["amount"]), "note": r["note"]}
                     for r in db.rows(ctx.conn, "SELECT * FROM lb_bill_debits WHERE bill_id=? ORDER BY line_no", (b["id"],))]
    out["computation"] = {k: float(f[k]) for k in ("gross_amount", "gst_amount", "bill_total", "sd_amount", "tds_amount", "recovery_amount", "recovery_max", "debit_amount", "net_payable",
                                                    "recoverable_from_vendor", "sd_pct", "gst_rate", "tds_rate")}
    out["computation"]["problem"] = f["problem"]
    out["backup"] = backup(ctx, b)
    out["recovery_asked"] = float(b["recovery_asked"]) if b["recovery_asked"] is not None else None
    # every part counts as work done: work order items, extra items and rate differences (the same gross the computation uses)
    done_before = _d(db.row(ctx.conn, "SELECT COALESCE(SUM(gross_amount), 0) g FROM lb_bills WHERE wo_id=? AND status='approved' AND seq<?", (wo["id"], b["seq"]))["g"])
    this_a = f["gross_amount"]
    sd = sd_position(ctx, wo["id"])
    outstanding = advance_outstanding(ctx, wo["id"])
    out["position"] = {"work_previous": float(done_before), "work_this": float(this_a), "work_cumulative": float(done_before + this_a),
                       "advance_outstanding": float(outstanding), "advance_after": float(outstanding - (f["recovery_amount"] if b["status"] != br.APPROVED else ZERO)),
                       "sd_held": float(sd["sd_held"]), "sd_released": float(sd["sd_released"]), "sd_outstanding": float(sd["sd_outstanding"])}
    out["recoveries"] = [{"reference": r["reference"], "amount": float(r["amount"])} for r in
                         db.rows(ctx.conn, "SELECT a.reference, r.amount FROM lb_bill_recoveries r JOIN lb_advances a ON a.id=r.advance_id WHERE r.bill_id=? ORDER BY a.reference", (b["id"],))]
    out.update(vendor_invoice_no=b["vendor_invoice_no"], vendor_invoice_date=b["vendor_invoice_date"], remarks=b["remarks"], last_remarks=b["last_remarks"],
               submitted_by_name=_name(ctx, b["submitted_by"]), submitted_at=b["submitted_at"], certified_by_name=_name(ctx, b["certified_by"]), certified_at=b["certified_at"],
               approved_by_name=_name(ctx, b["approved_by"]), approved_at=b["approved_at"], gst_registered=bool(_vendor(ctx, b["vendor_id"])["gst_registered"]),
               sheets=_sheets(ctx, b["id"]), debit_categories=[[k, v] for k, v in br.DEBIT_CATEGORIES.items()], today=core.today().isoformat())
    prep, site = a.can(scope.BILL_PREPARE, b["site_id"]), b["site_id"]
    pl = open_list(ctx, b)
    out["weekly_list"] = {"id": pl["id"], "number": pl["number"]} if pl else None
    out["dlr_only"] = is_dlr_only(ctx, b, wo)
    out["can"] = {"edit": b["status"] == br.DRAFT and prep, "submit": b["status"] == br.DRAFT and prep, "delete": b["status"] == br.DRAFT and prep and not b["submitted_at"],
                  "certify": b["status"] == br.SUBMITTED and a.can(scope.BILL_CERTIFY, site), "approve": b["status"] == br.CERTIFIED and a.can(scope.PAY_FINAL, site),
                  "return": (b["status"] == br.SUBMITTED and a.can(scope.BILL_CERTIFY, site)) or (b["status"] == br.CERTIFIED and a.can(scope.PAY_FINAL, site)),
                  "mark_paid": b["status"] == br.APPROVED and a.can(scope.PAY_MARK_PAID) and _d(b["net_payable"]) - _d(b["paid_amount"]) > 0}
    if pl:                                                      # inside an open weekly payment list: every step is taken on the list
        for k in ("submit", "delete", "certify", "approve", "return"):
            out["can"][k] = False
    out["history"] = [{"at": r["at"], "actor": _name(ctx, r["actor_id"]) or "System", "action": r["action"], "remarks": r["remarks"]}
                      for r in db.rows(ctx.conn, "SELECT at, actor_id, action, remarks FROM timeline WHERE entity_type='lb_bill' AND entity_id=? ORDER BY id", (b["id"],))]
    return out


def list_bills(ctx: Ctx) -> dict:
    """Every bill and SD release this person may see, and the work orders a bill can be raised on."""
    a = acc.load(ctx)
    acc.need(a, scope.PAY_VIEW, what="see RA bills")
    ok = lambda sid: a.sees_project(sid) and a.can(scope.PAY_VIEW, sid)
    bills = [_summary(ctx, b) for b in db.rows(ctx.conn, "SELECT * FROM lb_bills WHERE company_id=? ORDER BY created_at DESC", (ctx.company_id,)) if ok(b["site_id"])]
    orders = [{"id": w["id"], "number": w["number"], "vendor": w["vendor"], "project_code": w["code"]} for w in
              db.rows(ctx.conn, """SELECT w.id, w.number, w.site_id, v.name vendor, s.code FROM lb_work_orders w JOIN lb_vendors v ON v.id=w.vendor_id JOIN sites s ON s.id=w.site_id
                                   WHERE w.company_id=? AND w.status='active' ORDER BY w.number""", (ctx.company_id,)) if ok(w["site_id"]) and a.can(scope.BILL_PREPARE, w["site_id"])]
    releases = [_release_out(ctx, r) for r in db.rows(ctx.conn, "SELECT * FROM lb_sd_releases WHERE company_id=? ORDER BY requested_at DESC", (ctx.company_id,)) if ok(r["site_id"])]
    return {"bills": bills, "work_orders": orders, "sd_releases": releases,
            "can": {"final": a.can(scope.PAY_FINAL), "mark_paid": a.can(scope.PAY_MARK_PAID), "request_release": a.can(scope.SD_REQUEST)}}


def for_work_order(ctx: Ctx, wo_id) -> dict:
    """The bills of one work order, its SD position and whether a new bill or an SD release can be asked for."""
    a = acc.load(ctx)
    wo = _wo(ctx, wo_id)
    acc.need(a, scope.PAY_VIEW, wo["site_id"], "see RA bills")
    sd = sd_position(ctx, wo["id"])
    info = start_info(ctx, wo["id"])
    return {"wo_id": wo["id"], "bills": [_summary(ctx, b) for b in db.rows(ctx.conn, "SELECT * FROM lb_bills WHERE wo_id=? ORDER BY seq", (wo["id"],))],
            "sd_held": float(sd["sd_held"]), "sd_released": float(sd["sd_released"]), "sd_outstanding": float(sd["sd_outstanding"]),
            "sd_releases": [_release_out(ctx, r) for r in db.rows(ctx.conn, "SELECT * FROM lb_sd_releases WHERE wo_id=? ORDER BY requested_at", (wo["id"],))],
            "can_create": info["can_create"], "cannot_create_reason": info["reason"], "period_from": info["period_from"], "next_number": info["next_number"],
            "can_request_release": a.can(scope.SD_REQUEST, wo["site_id"]) and sd["sd_outstanding"] - sd["requested"] > 0}


# ------------------------------------------------------------------ security deposit release
def _release(ctx: Ctx, release_id) -> dict:
    r = db.row(ctx.conn, "SELECT * FROM lb_sd_releases WHERE id=? AND company_id=?", (release_id if isinstance(release_id, str) else "", ctx.company_id))
    if not r:
        raise NotFound("SD release not found")
    return r


def _release_out(ctx: Ctx, r: dict) -> dict:
    wo, v = _wo(ctx, r["wo_id"]), _vendor(ctx, r["vendor_id"])
    names = {"requested": "Waiting for approval", "approved": "Approved, to be paid", "rejected": "Rejected", "paid": "Paid"}
    return {"id": r["id"], "reference": r["reference"], "wo_id": wo["id"], "wo_number": wo["number"], "site_id": r["site_id"], "vendor": v["name"], "amount": float(r["amount"]),
            "reason": r["reason"], "status": r["status"], "status_name": names[r["status"]], "requested_by_name": _name(ctx, r["requested_by"]), "requested_at": r["requested_at"],
            "decided_by_name": _name(ctx, r["decided_by"]), "decided_at": r["decided_at"], "decision_remarks": r["decision_remarks"],
            "paid_amount": float(r["paid_amount"]) if r["paid_amount"] is not None else None, "pay_date": r["pay_date"], "pay_ref": r["pay_ref"]}


def request_release(ctx: Ctx, data: dict) -> dict:
    """The PM asks for some or all of the security deposit held on a work order to be released, at any time."""
    a = acc.load(ctx)
    wo = _wo(ctx, data.get("wo_id"))
    acc.need(a, scope.SD_REQUEST, wo["site_id"], "request an SD release")
    site = _open_site(ctx, wo["site_id"])
    amount = inputs.money(data.get("amount"), "Amount")
    sd = sd_position(ctx, wo["id"])
    free = sd["sd_outstanding"] - sd["requested"]
    if amount <= 0 or amount > free:
        raise RuleError("The amount must be more than zero and not more than the Rs. %s of security deposit held and not already asked for" % br.fmt(max(free, ZERO)))
    reason = inputs.text(data.get("reason"), "Reason", 300, required=True)
    key = "labour.sdr.%s" % wo["site_id"]
    ctx.conn.execute("INSERT INTO counters(key, value) VALUES (?,0) ON CONFLICT(key) DO NOTHING", (key,))
    ctx.conn.execute("UPDATE counters SET value=value+1 WHERE key=?", (key,))
    ref = "SDR/%s/%04d" % (site["code"], ctx.conn.execute("SELECT value FROM counters WHERE key=?", (key,)).fetchone()[0])
    rid = db.new_id()
    ctx.conn.execute("""INSERT INTO lb_sd_releases(id, company_id, site_id, wo_id, vendor_id, reference, amount, reason, status, requested_by, requested_at)
                        VALUES (?,?,?,?,?,?,?,?,'requested',?,?)""", (rid, ctx.company_id, wo["site_id"], wo["id"], wo["vendor_id"], ref, inputs.db_num(amount), reason, ctx.id, core.now()))
    core.emit(ctx, "labour.sd_release.requested", "lb_sd_release", rid, ctx.id, ctx.company_id, reference=ref, wo=wo["number"], amount=float(amount), reason=reason)
    core.notify(ctx.conn, _global(ctx, scope.MANAGING_PARTNER), "SD release %s of Rs. %s on %s is waiting for your approval" % (ref, br.fmt(amount), wo["number"]), "#/labour/bills", skip=ctx.id)
    return _release_out(ctx, _release(ctx, rid))


def decide_release(ctx: Ctx, release_id, approve_it: bool, remarks=None) -> dict:
    r = _release(ctx, release_id)
    acc.need(acc.load(ctx), scope.PAY_FINAL, r["site_id"], "decide an SD release")
    _open_site(ctx, r["site_id"])
    if r["status"] != "requested":
        raise RuleError("This release has already been decided")
    note = inputs.text(remarks, "A reason for rejecting" if not approve_it else "Remarks", 300, required=not approve_it)
    if approve_it and _d(r["amount"]) > sd_position(ctx, r["wo_id"])["sd_outstanding"]:
        raise RuleError("More than the security deposit still held would be released")
    ctx.conn.execute("UPDATE lb_sd_releases SET status=?, decided_by=?, decided_at=?, decision_remarks=? WHERE id=?", ("approved" if approve_it else "rejected", ctx.id, core.now(), note, r["id"]))
    core.emit(ctx, "labour.sd_release.approved" if approve_it else "labour.sd_release.rejected", "lb_sd_release", r["id"], ctx.id, ctx.company_id, reference=r["reference"], remarks=note)
    core.notify(ctx.conn, [r["requested_by"]] + (_global(ctx, scope.ACCOUNTS) if approve_it else []), "SD release %s was %s" % (r["reference"], "approved" if approve_it else "rejected: " + note),
                "#/labour/bills", skip=ctx.id)
    return _release_out(ctx, _release(ctx, r["id"]))


def mark_release_paid(ctx: Ctx, release_id, data: dict) -> dict:
    r = _release(ctx, release_id)
    acc.need(acc.load(ctx), scope.PAY_MARK_PAID, r["site_id"], "record an SD release payment")
    if r["status"] != "approved":
        raise RuleError("Only an approved, unpaid release can be marked as paid" if r["status"] != "paid" else "This release is already marked as paid")
    day = att.parse_day(data.get("pay_date"), "Payment date")
    if day > core.today():
        raise RuleError("The payment date cannot be in the future")
    _not_before(day, r["decided_at"], "the release was approved")
    ref = inputs.text(data.get("pay_ref"), "Payment reference", 120, required=True)
    ctx.conn.execute("UPDATE lb_sd_releases SET status='paid', paid_amount=amount, pay_date=?, pay_ref=?, pay_marked_by=?, pay_marked_at=? WHERE id=?", (day.isoformat(), ref, ctx.id, core.now(), r["id"]))
    paylog.screen_payment(ctx, paylog.SD_RELEASE, r, r["reference"], _d(r["amount"]), day.isoformat(), ref)
    core.emit(ctx, "labour.sd_release.paid", "lb_sd_release", r["id"], ctx.id, ctx.company_id, reference=r["reference"], pay_date=day.isoformat(), pay_ref=ref)
    return _release_out(ctx, _release(ctx, r["id"]))


# ------------------------------------------------------------------ what waits on a person
def waiting(ctx: Ctx) -> list[dict]:
    a = acc.for_member(ctx, ctx.id)
    out = []
    for b in db.rows(ctx.conn, "SELECT * FROM lb_bills WHERE company_id=? AND status IN ('submitted', 'certified') ORDER BY updated_at", (ctx.company_id,)):
        mine = (b["status"] == br.SUBMITTED and a.sees_project(b["site_id"]) and a.can(scope.BILL_CERTIFY, b["site_id"])) or (b["status"] == br.CERTIFIED and a.can(scope.PAY_FINAL, b["site_id"]))
        if mine and not open_list(ctx, b):                      # a bill inside a weekly payment list is decided with the list
            f, v = _figures(ctx, b, strict=False), _vendor(ctx, b["vendor_id"])
            out.append({"kind": "RA bill", "number": b["number"], "what": "%s, %s to %s" % (v["name"], inputs.nice_date(b["period_from"]), inputs.nice_date(b["period_to"])), "who": _name(ctx, b["submitted_by"]) or "",
                        "value": float(f["net_payable"]), "href": _link(b["id"])})
    if a.can(scope.PAY_FINAL):
        for r in db.rows(ctx.conn, "SELECT * FROM lb_sd_releases WHERE company_id=? AND status='requested' ORDER BY requested_at", (ctx.company_id,)):
            out.append({"kind": "SD release", "number": r["reference"], "what": "%s: %s" % (_vendor(ctx, r["vendor_id"])["name"], r["reason"]), "who": _name(ctx, r["requested_by"]) or "",
                        "value": float(r["amount"]), "href": "#/labour/bills"})
    if a.can(scope.PAY_MARK_PAID):                                # Accounts: approved bills and SD releases still to be paid
        for b in db.rows(ctx.conn, "SELECT * FROM lb_bills WHERE company_id=? AND status='approved' AND net_payable>paid_amount ORDER BY approved_at", (ctx.company_id,)):
            out.append({"kind": "RA bill to pay", "number": b["number"], "what": "%s%s" % (_vendor(ctx, b["vendor_id"])["name"], ", part paid" if _d(b["paid_amount"]) > 0 else ""),
                        "who": _name(ctx, b["approved_by"]) or "", "value": float(_d(b["net_payable"]) - _d(b["paid_amount"])), "href": _link(b["id"])})
        for r in db.rows(ctx.conn, "SELECT * FROM lb_sd_releases WHERE company_id=? AND status='approved' ORDER BY decided_at", (ctx.company_id,)):
            out.append({"kind": "SD release to pay", "number": r["reference"], "what": "%s: %s" % (_vendor(ctx, r["vendor_id"])["name"], r["reason"]), "who": _name(ctx, r["decided_by"]) or "",
                        "value": float(r["amount"]), "href": "#/labour/bills"})
    return out
