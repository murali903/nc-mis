"""Payments and the Tally import (requirements section 9).

Payments are made and booked in Tally. The MIS learns of them from a file Accounts uploads:

  1. the file is checked against the format; one bad row rejects the whole file, with a row-by-row list
  2. rows already imported (same voucher number, date and amount) are skipped
  3. rows whose ledger name is no vendor's Tally ledger name are ignored ("not a labour vendor")
  4. each remaining row is matched to a payable: by MIS reference; otherwise by vendor + project + exact
     amount, only when exactly one payable fits
  5. a preview shows Matched, Needs review and Ignored. Nothing is posted until Accounts confirms
  6. on confirm the matched payables turn Paid or Part paid, and the rest wait in "Needs review"

A payable is anything approved and unpaid: a weekly payment row or an ad hoc advance (both are rows of
lb_advances), the net of an approved RA bill, an approved SD release.

A row in "Needs review" is resolved by allocating it to open payables of that vendor (split allowed), by
recording it as an unapproved payment on a work order (an ad hoc advance, flagged to the Managing
Partner), or by marking it as not related to labour bills. A payment is never deleted: a wrong
allocation is reversed, and the administrator can roll back a whole import.

The preview keeps nothing on the server: confirming sends the same file again and it is read afresh.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
from decimal import Decimal, InvalidOperation

from .. import core, db
from ..core import Ctx, Forbidden, NotFound
from ..domain.model import RuleError
from . import access as acc
from . import inputs, paylog
from .rules import scope

ZERO = Decimal(0)
COLUMNS = ("Payment Date", "Tally Voucher No", "Party Ledger Name", "Amount", "Project Code", "MIS Reference", "Bank Reference", "Narration")
MANDATORY = COLUMNS[:5]
MAX_ROWS = 2000
MAX_FILE = 4 * 1024 * 1024
KIND_NAMES = {paylog.ADVANCE: "Advance", paylog.BILL: "RA bill", paylog.SD_RELEASE: "SD release"}
_AMOUNT = re.compile(r"^\d+(\.\d{1,2})?$")
_DATE = re.compile(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$")


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def _name(ctx: Ctx, member_id) -> str | None:
    m = ctx.members.get(member_id) if member_id else None
    return m.name if m else None


def _norm(s) -> str:
    return " ".join(str(s or "").split()).lower()


# ------------------------------------------------------------------ payables: what is approved and not yet paid
def payables(ctx: Ctx, vendor_id: str | None = None, with_part_paid: bool = True) -> list[dict]:
    """Every open payable of the company (or of one vendor), oldest approval first. An advance or SD release paid for
    less than was approved stays here with its balance (marked part paid), so what is still owed is never out of sight."""
    out = []
    v_sql, v_arg = (" AND a.vendor_id=?", (vendor_id,)) if vendor_id else ("", ())
    states = "('approved', 'paid')" if with_part_paid else "('approved')"
    for r in db.rows(ctx.conn, """SELECT a.*, w.number wo_number FROM lb_advances a JOIN lb_work_orders w ON w.id=a.wo_id
                                  WHERE a.company_id=? AND a.status IN %s%s ORDER BY a.decided_at, a.reference""" % (states, v_sql), (ctx.company_id,) + v_arg):
        left = _d(r["amount"]) - (_d(r["paid_amount"]) if r["status"] == "paid" else ZERO)
        if left > 0 and not r["unapproved"] and not r["cancelled_at"]:          # a cancelled payment (or cancelled balance) is not owed any more
            out.append({"kind": paylog.ADVANCE, "type_name": "Weekly payment" if r["kind"] == 1 else "Ad hoc advance", "id": r["id"], "reference": r["reference"],
                        "vendor_id": r["vendor_id"], "site_id": r["site_id"], "wo_id": r["wo_id"], "wo_number": r["wo_number"], "open": left, "approved_at": r["decided_at"],
                        "part_paid": r["status"] == "paid", "href": "#/labour/payments/" + r["list_id"] if r["list_id"] else "#/labour/payments"})
    for r in db.rows(ctx.conn, """SELECT a.*, w.number wo_number FROM lb_bills a JOIN lb_work_orders w ON w.id=a.wo_id
                                  WHERE a.company_id=? AND a.status='approved' AND a.net_payable>a.paid_amount%s ORDER BY a.approved_at""" % v_sql, (ctx.company_id,) + v_arg):
        out.append({"kind": paylog.BILL, "type_name": "RA bill", "id": r["id"], "reference": r["number"], "vendor_id": r["vendor_id"], "site_id": r["site_id"], "wo_id": r["wo_id"],
                    "wo_number": r["wo_number"], "open": _d(r["net_payable"]) - _d(r["paid_amount"]), "approved_at": r["approved_at"], "part_paid": _d(r["paid_amount"]) > 0,
                    "href": "#/labour/bills/" + r["id"]})
    for r in db.rows(ctx.conn, """SELECT a.*, w.number wo_number FROM lb_sd_releases a JOIN lb_work_orders w ON w.id=a.wo_id
                                  WHERE a.company_id=? AND a.status IN %s%s ORDER BY a.decided_at""" % (states, v_sql), (ctx.company_id,) + v_arg):
        left = _d(r["amount"]) - (_d(r["paid_amount"]) if r["status"] == "paid" else ZERO)
        if left > 0:
            out.append({"kind": paylog.SD_RELEASE, "type_name": "SD release", "id": r["id"], "reference": r["reference"], "vendor_id": r["vendor_id"], "site_id": r["site_id"],
                        "wo_id": r["wo_id"], "wo_number": r["wo_number"], "open": left, "approved_at": r["decided_at"], "part_paid": r["status"] == "paid", "href": "#/labour/bills"})
    return out


def _lookups(ctx: Ctx) -> tuple[dict, dict]:
    vendors = {v["id"]: v for v in db.rows(ctx.conn, "SELECT * FROM lb_vendors WHERE company_id=?", (ctx.company_id,))}
    sites = {s["id"]: s for s in db.rows(ctx.conn, "SELECT id, code, name FROM sites WHERE company_id=?", (ctx.company_id,))}
    return vendors, sites


def _age(stamp, today: dt.date) -> int | None:
    at = core.to_ist(stamp)
    return (today - at.date()).days if at else None


def queue(ctx: Ctx) -> dict:
    """The payables queue: one list of everything approved and unpaid, across projects."""
    a = acc.load(ctx)
    acc.need(a, scope.TALLY_VIEW, what="see the payables queue")
    vendors, sites = _lookups(ctx)
    today = core.today()
    rows = []
    for p in payables(ctx):
        v, s = vendors[p["vendor_id"]], sites[p["site_id"]]
        rows.append({"kind": p["kind"], "type_name": p["type_name"], "id": p["id"], "reference": p["reference"], "vendor_id": v["id"], "vendor": v["name"], "vendor_code": v["code"],
                     "tally_ledger_name": v["tally_ledger_name"], "project_code": s["code"], "site_id": s["id"], "wo_number": p["wo_number"], "amount": float(p["open"]),
                     "part_paid": p["part_paid"], "approved_at": p["approved_at"], "age_days": _age(p["approved_at"], today), "href": p["href"],
                     "bank_account_name": v["bank_account_name"], "bank_account_no": v["bank_account_no"], "bank_ifsc": v["bank_ifsc"], "bank_name": v["bank_name"]})
    by_project: dict = {}
    for r in rows:
        by_project[r["project_code"]] = by_project.get(r["project_code"], 0) + r["amount"]
    out = {"rows": rows, "total": sum(r["amount"] for r in rows), "by_project": [{"project_code": k, "amount": v} for k, v in sorted(by_project.items())],
           "no_ledger": sorted({r["vendor"] for r in rows if not r["tally_ledger_name"]}), "review_count": _review_count(ctx),
           "can": {"import": a.can(scope.PAY_MARK_PAID), "bank": a.sees_bank_details()}}
    return acc.shaped(a, out) if not a.sees_bank_details() else out


def _review_count(ctx: Ctx) -> int:
    return db.row(ctx.conn, "SELECT COUNT(*) n FROM lb_tally_payments WHERE company_id=? AND status='review'", (ctx.company_id,))["n"]


def _xlsx(rows: list[list], widths=(14, 18, 30, 14, 14, 22, 20, 30)) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    sh = wb.active
    sh.title = "Payments"
    sh.append(list(COLUMNS))
    for c in sh[1]:
        c.font = Font(bold=True)
    for r in rows:
        sh.append(r)
    for col, w in zip("ABCDEFGH", widths):
        sh.column_dimensions[col].width = w
    for row in sh.iter_rows(min_row=2, min_col=1, max_col=2):         # date and voucher number stay text, as typed
        for c in row:
            c.number_format = "@"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def queue_xlsx(ctx: Ctx) -> tuple[bytes, str]:
    """The queue in the import format: ledger name, amount, project code and MIS reference filled in. Accounts adds the
    payment date and the voucher number after paying and uploads the same file back."""
    a = acc.load(ctx)
    acc.need(a, scope.PAY_MARK_PAID, what="export the payables queue")
    q = queue(ctx)
    return _xlsx([["", "", r["tally_ledger_name"] or "", r["amount"], r["project_code"], r["reference"], "", "%s, %s" % (r["type_name"], r["vendor"])] for r in q["rows"]]), \
        "payables-%s" % core.today().isoformat()


def template_xlsx(ctx: Ctx) -> tuple[bytes, str]:
    acc.need(acc.load(ctx), scope.TALLY_VIEW, what="download the import template")
    return _xlsx([]), "tally-import-template"


# ------------------------------------------------------------------ reading the file
def _cells(filename: str, blob: bytes) -> list[list]:
    name = (filename or "").lower()
    if not blob:
        raise RuleError("The file is empty")
    if len(blob) > MAX_FILE:
        raise RuleError("The file is larger than 4 MB")
    if name.endswith(".csv"):
        try:
            text = blob.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = blob.decode("latin-1")
        return [row for row in csv.reader(io.StringIO(text))]
    if name.endswith(".xlsx"):
        try:
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(blob), read_only=True, data_only=True)
            return [list(row) for row in wb.worksheets[0].iter_rows(values_only=True)]
        except Exception:
            raise RuleError("This Excel file could not be read. Save it again as .xlsx or .csv and try again.")
    raise RuleError("The import file must be an Excel (.xlsx) or CSV file")


def _blank(row) -> bool:
    return all(c is None or str(c).strip() == "" for c in row)


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v == int(v):
        v = int(v)                                             # Excel gives a voucher number typed as 123 back as 123.0
    return " ".join(str(v).split())


def _date_of(v) -> dt.date | None:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    m = _DATE.match(_text(v))
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def _amount_of(v) -> Decimal | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        try:
            d = Decimal(str(v))
        except InvalidOperation:
            return None
        return d.quantize(Decimal("0.01")) if d == d.quantize(Decimal("0.01")) else None
    s = _text(v)
    return Decimal(s) if _AMOUNT.match(s) else None


def parse(filename: str, blob: bytes) -> tuple[list[dict], list[dict]]:
    """(rows, errors). A row: sheet row number, date, voucher number, ledger name, amount, project code, reference, bank reference, narration.
    Any error means the file is rejected."""
    grid = [r for r in _cells(filename, blob)]
    while grid and _blank(grid[0]):
        grid.pop(0)
    if not grid:
        raise RuleError("The file has no rows")
    head = {_norm(c): n for n, c in enumerate(grid[0]) if _norm(c)}
    missing = [c for c in MANDATORY if _norm(c) not in head]
    if missing:
        raise RuleError("The file does not have the column%s: %s. The headings must be exactly: %s." % ("" if len(missing) == 1 else "s", ", ".join(missing), ", ".join(COLUMNS)))
    col = {c: head.get(_norm(c)) for c in COLUMNS}
    data = [(n, r) for n, r in enumerate(grid[1:], 2) if not _blank(r)]
    if not data:
        raise RuleError("The file has the headings but no payments under them")
    if len(data) > MAX_ROWS:
        raise RuleError("The file has more than %d payments. Split it into smaller files." % MAX_ROWS)
    today = core.today()
    rows, errors = [], []
    for n, r in data:
        get = lambda c: (r[col[c]] if col[c] is not None and col[c] < len(r) else None)
        problems = []
        day = _date_of(get("Payment Date"))
        if _text(get("Payment Date")) == "":
            problems.append("Payment Date is missing")
        elif day is None:
            problems.append("Payment Date must be DD-MM-YYYY, for example 18-12-2026")
        elif day > today:
            problems.append("Payment Date is in the future")
        voucher = _text(get("Tally Voucher No"))
        if not voucher:
            problems.append("Tally Voucher No is missing")
        ledger = _text(get("Party Ledger Name"))
        if not ledger:
            problems.append("Party Ledger Name is missing")
        amount = _amount_of(get("Amount"))
        if _text(get("Amount")) == "":
            problems.append("Amount is missing")
        elif amount is None or amount <= 0 or amount > inputs.MAX_MONEY:
            problems.append("Amount must be rupees in digits only, more than zero, for example 13500.00")
        project = _text(get("Project Code")).upper()
        if not project:
            problems.append("Project Code is missing")
        if problems:
            errors.append({"row": n, "problems": problems})
            continue
        rows.append({"row": n, "pay_date": day.isoformat(), "voucher_no": voucher[:60], "ledger_name": ledger[:200], "amount": amount, "project_code": project[:30],
                     "mis_reference": _text(get("MIS Reference")).upper()[:80] or None, "bank_reference": _text(get("Bank Reference"))[:120] or None,
                     "narration": _text(get("Narration"))[:300] or None})
    return rows, errors


# ------------------------------------------------------------------ matching
def _by_reference(open_items: list[dict], reference: str) -> dict | None:
    """The payable with this MIS reference. A weekly payment row is also found when its last part is written with a slash (WP/ZPB/0051/03)."""
    wanted = {reference}
    if reference.count("/") >= 3:
        head, _, tail = reference.rpartition("/")
        wanted.add(head + "-" + tail)
    for p in open_items:
        if p["reference"].upper() in wanted:
            return p
    return None


def _known_reference(ctx: Ctx, reference: str) -> str | None:
    """Why a reference that is not among the open payables is not: it is paid already, it is not approved, or it does not exist."""
    alt = reference
    if reference.count("/") >= 3:
        head, _, tail = reference.rpartition("/")
        alt = head + "-" + tail
    for table, column in (("lb_advances", "reference"), ("lb_bills", "number"), ("lb_sd_releases", "reference")):
        r = db.row(ctx.conn, "SELECT status FROM %s WHERE company_id=? AND upper(%s) IN (?, ?)" % (table, column), (ctx.company_id, reference, alt))
        if r:
            return "%s is already fully paid" % reference if r["status"] in ("paid", "approved") else "%s is not approved (it is %s)" % (reference, r["status"])
    return None


def classify(ctx: Ctx, rows: list[dict]) -> list[dict]:
    """Each row with what would happen to it: `outcome` is matched, review, ignored or duplicate, with the reason."""
    vendors, sites = _lookups(ctx)
    by_ledger: dict = {}
    for v in vendors.values():
        if v["tally_ledger_name"]:
            by_ledger.setdefault(_norm(v["tally_ledger_name"]), []).append(v)
    site_by_code = {s["code"].upper(): s for s in sites.values() if s["code"]}
    open_items = payables(ctx, with_part_paid=True)
    left = {(p["kind"], p["id"]): p["open"] for p in open_items}
    seen = set()
    out = []
    for r in rows:
        o = dict(r, outcome=None, note=None, vendor_id=None, vendor=None, site_id=None, target=None)
        key = (r["voucher_no"].lower(), r["pay_date"], r["amount"])
        old = db.row(ctx.conn, "SELECT 1 FROM lb_tally_payments WHERE company_id=? AND lower(voucher_no)=? AND pay_date=? AND amount=? AND status<>'rolled_back'",
                     (ctx.company_id, key[0], key[1], inputs.db_num(key[2])))
        if old or key in seen:
            o.update(outcome="duplicate", note="Already imported (same voucher number, date and amount)" if old else "The same voucher, date and amount is on an earlier row of this file")
            out.append(o)
            continue
        seen.add(key)
        match = by_ledger.get(_norm(r["ledger_name"]), [])
        if len(match) != 1:
            why = "Not a labour vendor" if not match else "More than one vendor has this Tally ledger name"
            p = _by_reference(open_items, r["mis_reference"]) if r["mis_reference"] else None
            if p:                                  # the reference is one of ours, so this money must not drop out of sight
                v, site = vendors[p["vendor_id"]], site_by_code.get(r["project_code"])
                o.update(outcome="review", vendor_id=v["id"], vendor=v["name"], site_id=site["id"] if site else None,
                         note="%s belongs to %s, but the ledger name \"%s\" is not saved as that vendor's Tally ledger name" % (p["reference"], v["name"], r["ledger_name"]))
            else:
                o.update(outcome="ignored", note=why)
            out.append(o)
            continue
        v = match[0]
        site = site_by_code.get(r["project_code"])
        o.update(vendor_id=v["id"], vendor=v["name"], site_id=site["id"] if site else None)
        mine = [p for p in open_items if p["vendor_id"] == v["id"] and left[(p["kind"], p["id"])] > 0]
        target = note = None
        if r["mis_reference"]:
            p = _by_reference(open_items, r["mis_reference"])
            if p is None:
                note = _known_reference(ctx, r["mis_reference"]) or "No payable has the reference %s" % r["mis_reference"]
            elif p["vendor_id"] != v["id"]:
                note = "%s belongs to another vendor (%s)" % (r["mis_reference"], vendors[p["vendor_id"]]["name"])
            elif left[(p["kind"], p["id"])] <= 0:
                note = "%s is already fully paid by an earlier row of this file" % p["reference"]
            elif r["amount"] > left[(p["kind"], p["id"])]:
                note = "The amount is more than the Rs. %s still to be paid on %s" % (core.inr(left[(p["kind"], p["id"])]), p["reference"])
            else:
                target = p
        elif site is None:
            note = "No project has the code %s" % r["project_code"]
        else:
            fits = [p for p in mine if p["site_id"] == site["id"] and left[(p["kind"], p["id"])] == r["amount"] and not p["part_paid"]]
            if len(fits) == 1:
                target = fits[0]
            else:
                note = "No MIS reference, and %s of this vendor on %s is for exactly this amount" % ("no open payable" if not fits else "more than one open payable", site["code"])
        if target:
            left[(target["kind"], target["id"])] -= r["amount"]
            o.update(outcome="matched", target={"kind": target["kind"], "id": target["id"], "reference": target["reference"], "type_name": target["type_name"],
                                                "part": left[(target["kind"], target["id"])] > 0})
        else:
            o.update(outcome="review", note=note)
        out.append(o)
    return out


def _preview_out(rows: list[dict]) -> dict:
    def line(o):
        return {"row": o["row"], "pay_date": o["pay_date"], "voucher_no": o["voucher_no"], "ledger_name": o["ledger_name"], "amount": float(o["amount"]), "project_code": o["project_code"],
                "mis_reference": o["mis_reference"], "bank_reference": o["bank_reference"], "vendor": o["vendor"], "note": o["note"],
                "pays": ("%s %s%s" % (o["target"]["type_name"], o["target"]["reference"], " (part)" if o["target"]["part"] else "")) if o["target"] else None}
    groups = {k: [line(o) for o in rows if o["outcome"] == k] for k in ("matched", "review", "ignored", "duplicate")}
    return {"ok": True, "errors": [], "matched": groups["matched"], "review": groups["review"], "ignored": groups["ignored"], "duplicates": groups["duplicate"],
            "matched_amount": sum(x["amount"] for x in groups["matched"]), "review_amount": sum(x["amount"] for x in groups["review"]), "row_count": len(rows)}


def preview(ctx: Ctx, filename: str, blob: bytes) -> dict:
    """What the file would do. Nothing is saved."""
    acc.need(acc.load(ctx), scope.PAY_MARK_PAID, what="import Tally payments")
    rows, errors = parse(filename, blob)
    if errors:
        return {"ok": False, "errors": errors, "row_count": len(rows) + len(errors)}
    return _preview_out(classify(ctx, rows))


# ------------------------------------------------------------------ posting a payment to a payable, and taking it back
def _post(ctx: Ctx, kind: str, target_id: str, amount: Decimal, pay_date: str, pay_ref: str | None) -> None:
    """Marks a payable as paid by this amount. The caller has already checked that it is open for at least this much."""
    now = core.now()
    if kind == paylog.ADVANCE:
        r = db.row(ctx.conn, "SELECT * FROM lb_advances WHERE id=? AND company_id=?", (target_id, ctx.company_id))
        paid = _d(r["paid_amount"]) if r and r["status"] == "paid" else ZERO
        if not r or r["status"] not in ("approved", "paid") or amount > _d(r["amount"]) - paid:
            raise RuleError("%s is no longer open for this amount. Read the file again." % (r["reference"] if r else "This advance"))
        ctx.conn.execute("UPDATE lb_advances SET status='paid', paid_amount=?, pay_date=?, pay_ref=?, pay_marked_by=?, pay_marked_at=? WHERE id=?",
                         (inputs.db_num(paid + amount), pay_date, pay_ref, ctx.id, now, r["id"]))
        core.emit(ctx, "labour.advance.paid", "lb_advance", r["id"], ctx.id, ctx.company_id, reference=r["reference"], paid_amount=float(amount), pay_date=pay_date, pay_ref=pay_ref)
    elif kind == paylog.BILL:
        r = db.row(ctx.conn, "SELECT * FROM lb_bills WHERE id=? AND company_id=?", (target_id, ctx.company_id))
        if not r or r["status"] != "approved" or amount > _d(r["net_payable"]) - _d(r["paid_amount"]):
            raise RuleError("%s is no longer open for this amount. Read the file again." % (r["number"] if r else "This bill"))
        ctx.conn.execute("UPDATE lb_bills SET paid_amount=?, pay_date=?, pay_ref=?, pay_marked_by=?, pay_marked_at=? WHERE id=?",
                         (inputs.db_num(_d(r["paid_amount"]) + amount), pay_date, pay_ref, ctx.id, now, r["id"]))
        core.log(ctx.conn, "lb_bill", r["id"], ctx.id, "Payment recorded", "Rs. %s on %s%s" % (core.inr(amount), inputs.nice_date(pay_date), ", " + pay_ref if pay_ref else ""))
        core.emit(ctx, "labour.bill.paid", "lb_bill", r["id"], ctx.id, ctx.company_id, number=r["number"], paid=float(amount), pay_date=pay_date, pay_ref=pay_ref)
    elif kind == paylog.SD_RELEASE:
        r = db.row(ctx.conn, "SELECT * FROM lb_sd_releases WHERE id=? AND company_id=?", (target_id, ctx.company_id))
        paid = _d(r["paid_amount"]) if r and r["status"] == "paid" else ZERO
        if not r or r["status"] not in ("approved", "paid") or amount > _d(r["amount"]) - paid:
            raise RuleError("%s is no longer open for this amount. Read the file again." % (r["reference"] if r else "This SD release"))
        ctx.conn.execute("UPDATE lb_sd_releases SET status='paid', paid_amount=?, pay_date=?, pay_ref=?, pay_marked_by=?, pay_marked_at=? WHERE id=?",
                         (inputs.db_num(paid + amount), pay_date, pay_ref, ctx.id, now, r["id"]))
        core.emit(ctx, "labour.sd_release.paid", "lb_sd_release", r["id"], ctx.id, ctx.company_id, reference=r["reference"], pay_date=pay_date, pay_ref=pay_ref)
    else:
        raise RuleError("Unknown kind of payable")


def _unpost(ctx: Ctx, kind: str, target_id: str, amount: Decimal, why: str) -> None:
    """Takes a payment back off a payable. Refused when a bill has already recovered the advance it paid."""
    if kind == paylog.ADVANCE:
        r = db.row(ctx.conn, "SELECT * FROM lb_advances WHERE id=?", (target_id,))
        new = _d(r["paid_amount"]) - amount
        if new < _d(r["recovered_amount"]):
            raise RuleError("%s: Rs. %s of this advance has already been recovered in an RA bill, so its payment cannot be reversed" % (r["reference"], core.inr(_d(r["recovered_amount"]))))
        if new > 0:
            ctx.conn.execute("UPDATE lb_advances SET paid_amount=? WHERE id=?", (inputs.db_num(new), r["id"]))
        elif r["unapproved"]:                                  # an unapproved payment existed only because of this payment
            ctx.conn.execute("UPDATE lb_advances SET status='rejected', paid_amount=NULL, pay_date=NULL, pay_ref=NULL, decision_remarks=? WHERE id=?", ("Payment reversed: " + why, r["id"]))
        else:
            ctx.conn.execute("UPDATE lb_advances SET status='approved', paid_amount=NULL, pay_date=NULL, pay_ref=NULL, pay_marked_by=NULL, pay_marked_at=NULL WHERE id=?", (r["id"],))
        core.emit(ctx, "labour.advance.payment_reversed", "lb_advance", r["id"], ctx.id, ctx.company_id, reference=r["reference"], amount=float(amount), reason=why)
    elif kind == paylog.BILL:
        r = db.row(ctx.conn, "SELECT * FROM lb_bills WHERE id=?", (target_id,))
        new = max(ZERO, _d(r["paid_amount"]) - amount)
        ctx.conn.execute("UPDATE lb_bills SET paid_amount=? WHERE id=?", (inputs.db_num(new), r["id"]))
        last = db.row(ctx.conn, """SELECT p.pay_date, p.bank_reference, p.voucher_no FROM lb_tally_allocations a JOIN lb_tally_payments p ON p.id=a.payment_id
                                   WHERE a.kind='bill' AND a.target_id=? AND a.reversed_at IS NULL ORDER BY p.pay_date DESC, a.created_at DESC LIMIT 1""", (r["id"],))
        ctx.conn.execute("UPDATE lb_bills SET pay_date=?, pay_ref=? WHERE id=?", (last["pay_date"] if last and new > 0 else None, _pay_ref(last) if last and new > 0 else None, r["id"]))
        core.log(ctx.conn, "lb_bill", r["id"], ctx.id, "Payment reversed", "Rs. %s. %s" % (core.inr(amount), why))
        core.emit(ctx, "labour.bill.payment_reversed", "lb_bill", r["id"], ctx.id, ctx.company_id, number=r["number"], amount=float(amount), reason=why)
    else:
        r = db.row(ctx.conn, "SELECT * FROM lb_sd_releases WHERE id=?", (target_id,))
        new = _d(r["paid_amount"]) - amount
        if new > 0:
            ctx.conn.execute("UPDATE lb_sd_releases SET paid_amount=? WHERE id=?", (inputs.db_num(new), r["id"]))
        else:
            ctx.conn.execute("UPDATE lb_sd_releases SET status='approved', paid_amount=NULL, pay_date=NULL, pay_ref=NULL, pay_marked_by=NULL, pay_marked_at=NULL WHERE id=?", (r["id"],))
        core.emit(ctx, "labour.sd_release.payment_reversed", "lb_sd_release", r["id"], ctx.id, ctx.company_id, reference=r["reference"], amount=float(amount), reason=why)


def _pay_ref(p: dict) -> str:
    return " / ".join(x for x in (p.get("bank_reference"), "Tally " + p["voucher_no"] if p.get("voucher_no") else None) if x) or "Tally import"


# ------------------------------------------------------------------ confirming an import
def _store(ctx: Ctx, source: str, filename: str | None, rows: list[dict]) -> dict:
    iid = db.new_id()
    n = {k: sum(1 for o in rows if o["outcome"] == k) for k in ("matched", "review", "ignored", "duplicate")}
    ignored = [{"row": o["row"], "voucher_no": o["voucher_no"], "ledger_name": o["ledger_name"], "amount": float(o["amount"]), "note": o["note"]} for o in rows if o["outcome"] in ("ignored", "duplicate")]
    ctx.conn.execute("""INSERT INTO lb_tally_imports(id, company_id, source, filename, row_count, rows_matched, rows_review, rows_ignored, rows_duplicate, ignored_rows, imported_by, imported_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (iid, ctx.company_id, source, core.clean(filename)[:200] or None, len(rows), n["matched"], n["review"], n["ignored"], n["duplicate"], json.dumps(ignored[:500]), ctx.id, core.now()))
    for o in rows:
        if o["outcome"] not in ("matched", "review"):
            continue
        pid = paylog.record(ctx, vendor_id=o["vendor_id"], pay_date=o["pay_date"], amount=o["amount"], source="import" if source == "file" else "manual", site_id=o["site_id"],
                            project_code=o["project_code"], import_id=iid, row_no=o["row"], voucher_no=o["voucher_no"], ledger_name=o["ledger_name"], mis_reference=o["mis_reference"],
                            bank_reference=o["bank_reference"], narration=o["narration"], status=paylog.MATCHED if o["outcome"] == "matched" else paylog.REVIEW, review_note=o["note"])
        if o["outcome"] == "matched":
            _post(ctx, o["target"]["kind"], o["target"]["id"], o["amount"], o["pay_date"], _pay_ref(o))
            paylog.allocate(ctx, pid, o["target"]["kind"], o["target"]["id"], o["amount"])
    core.emit(ctx, "labour.tally.imported", "lb_tally_import", iid, ctx.id, ctx.company_id, filename=filename, rows=len(rows), **n)
    return {"import_id": iid, "row_count": len(rows), "matched": n["matched"], "review": n["review"], "ignored": n["ignored"], "duplicates": n["duplicate"]}


def confirm(ctx: Ctx, filename: str, blob: bytes) -> dict:
    """Reads the same file again and posts it: matched rows pay their payables, the rest wait in "Needs review"."""
    acc.need(acc.load(ctx), scope.PAY_MARK_PAID, what="import Tally payments")
    rows, errors = parse(filename, blob)
    if errors:
        raise RuleError("The file has errors and was not imported. Check it again.")
    rows = classify(ctx, rows)
    if not any(o["outcome"] in ("matched", "review") for o in rows):
        raise RuleError("Nothing in this file is new: every row is already imported or is not a labour vendor's payment")
    return _store(ctx, "file", filename, rows)


def manual(ctx: Ctx, data: dict) -> dict:
    """Accounts keys one payment by hand when an import is not practical. It goes through the same matching."""
    acc.need(acc.load(ctx), scope.PAY_MARK_PAID, what="record a payment")
    vendors, sites = _lookups(ctx)
    v = vendors.get(data.get("vendor_id") if isinstance(data.get("vendor_id"), str) else "")
    if not v:
        raise RuleError("Choose the vendor")
    iso = inputs.date(data.get("pay_date"), "Payment date")
    if not iso:
        raise RuleError("Payment date is required")
    if dt.date.fromisoformat(iso) > core.today():
        raise RuleError("The payment date cannot be in the future")
    amount = inputs.money(data.get("amount"), "Amount")
    if amount is None or amount <= 0:
        raise RuleError("Amount must be more than zero")
    site = sites.get(data.get("site_id") if isinstance(data.get("site_id"), str) else "")
    if not site:
        raise RuleError("Choose the project")
    bank = inputs.text(data.get("bank_reference"), "Bank reference", 120, required=True)
    voucher = inputs.text(data.get("voucher_no"), "Tally voucher number", 60) or ("HAND-" + db.new_id()[:8].upper())
    row = {"row": 1, "pay_date": iso, "voucher_no": voucher, "ledger_name": v["tally_ledger_name"] or v["name"], "amount": amount, "project_code": site["code"],
           "mis_reference": (inputs.text(data.get("mis_reference"), "MIS reference", 80) or "").upper() or None, "bank_reference": bank,
           "narration": inputs.text(data.get("narration"), "Narration", 300)}
    if db.row(ctx.conn, "SELECT 1 FROM lb_tally_payments WHERE company_id=? AND lower(voucher_no)=? AND pay_date=? AND amount=? AND status<>'rolled_back'",
              (ctx.company_id, voucher.lower(), iso, inputs.db_num(amount))):
        raise RuleError("A payment with this voucher number, date and amount is already recorded")
    out = _classify_for_vendor(ctx, row, v, site)               # the vendor is chosen on the screen, so only the payable is looked for
    res = _store(ctx, "manual", None, [out])
    res["outcome"], res["note"] = out["outcome"], out["note"]
    return res


def _classify_for_vendor(ctx: Ctx, row: dict, v: dict, site: dict) -> dict:
    """Matching for one keyed payment: the vendor is known, so only the payable is looked for."""
    o = dict(row, outcome="review", note=None, vendor_id=v["id"], vendor=v["name"], site_id=site["id"], target=None)
    mine = payables(ctx, v["id"], with_part_paid=True)
    if row["mis_reference"]:
        p = _by_reference(mine, row["mis_reference"])
        if p and row["amount"] <= p["open"]:
            o.update(outcome="matched", target={"kind": p["kind"], "id": p["id"], "reference": p["reference"], "type_name": p["type_name"], "part": row["amount"] < p["open"]})
        else:
            o["note"] = _known_reference(ctx, row["mis_reference"]) or "No open payable of this vendor has the reference %s for this amount" % row["mis_reference"]
    else:
        fits = [p for p in mine if p["site_id"] == site["id"] and p["open"] == row["amount"] and not p["part_paid"]]
        if len(fits) == 1:
            o.update(outcome="matched", target={"kind": fits[0]["kind"], "id": fits[0]["id"], "reference": fits[0]["reference"], "type_name": fits[0]["type_name"], "part": False})
        else:
            o["note"] = "No MIS reference, and %s of this vendor on %s is for exactly this amount" % ("no open payable" if not fits else "more than one open payable", site["code"])
    return o


# ------------------------------------------------------------------ needs review
def _payment(ctx: Ctx, payment_id) -> dict:
    p = db.row(ctx.conn, "SELECT * FROM lb_tally_payments WHERE id=? AND company_id=?", (payment_id if isinstance(payment_id, str) else "", ctx.company_id))
    if not p:
        raise NotFound("Payment not found")
    return p


def _next_advance_ref(ctx: Ctx, site: dict) -> str:
    key = "labour.adv.%s" % site["id"]
    ctx.conn.execute("INSERT INTO counters(key, value) VALUES (?,0) ON CONFLICT(key) DO NOTHING", (key,))
    ctx.conn.execute("UPDATE counters SET value=value+1 WHERE key=?", (key,))
    return "ADV/%s/%04d" % (site["code"], ctx.conn.execute("SELECT value FROM counters WHERE key=?", (key,)).fetchone()[0])


def resolve(ctx: Ctx, payment_id, data: dict) -> dict:
    """Accounts settles a payment in "Needs review": parts of it to open payables of the vendor, and what nobody had approved
    to a work order as an unapproved payment. The parts must add up to what is still unallocated."""
    acc.need(acc.load(ctx), scope.PAY_MARK_PAID, what="resolve a payment")
    p = _payment(ctx, payment_id)
    if p["status"] != paylog.REVIEW:
        raise RuleError("This payment is not waiting for review")
    free = _d(p["amount"]) - paylog.allocated(ctx, p["id"])
    parts = core.rows_in(data.get("allocations"), "allocations", 50)
    loose = core.rows_in(data.get("unapproved"), "unapproved payments", 20)
    if not parts and not loose:
        raise RuleError("Choose what this payment paid")
    mine = {(x["kind"], x["id"]): x for x in payables(ctx, p["vendor_id"], with_part_paid=True)}
    total = ZERO
    todo = []
    for raw in parts:
        x = mine.get((raw.get("kind"), raw.get("id")))
        if not x:
            raise RuleError("One of the chosen items is not an open payable of this vendor any more. Reload the page.")
        amount = inputs.money(raw.get("amount"), "Amount")
        if amount is None or amount <= 0 or amount > x["open"]:
            raise RuleError("%s: the amount must be more than zero and not more than the Rs. %s still to be paid" % (x["reference"], core.inr(x["open"])))
        x["open"] -= amount
        total += amount
        todo.append((x, amount))
    extra = []
    for raw in loose:
        wo = db.row(ctx.conn, """SELECT w.id, w.number, w.site_id, w.vendor_id, w.status, s.code FROM lb_work_orders w JOIN sites s ON s.id=w.site_id
                                 WHERE w.id=? AND w.company_id=?""", (raw.get("wo_id") if isinstance(raw.get("wo_id"), str) else "", ctx.company_id))
        if not wo or wo["vendor_id"] != p["vendor_id"] or wo["status"] not in ("active", "closed"):
            raise RuleError("Choose an issued work order of this vendor for the unapproved payment")
        amount = inputs.money(raw.get("amount"), "Amount")
        if amount is None or amount <= 0:
            raise RuleError("The unapproved amount must be more than zero")
        total += amount
        extra.append((wo, amount))
    if total != free:
        raise RuleError("The parts add up to Rs. %s but Rs. %s of this payment is to be allocated" % (core.inr(total), core.inr(free)))
    ref = _pay_ref(p)
    for x, amount in todo:
        _post(ctx, x["kind"], x["id"], amount, p["pay_date"], ref)
        paylog.allocate(ctx, p["id"], x["kind"], x["id"], amount)
    vendor = db.row(ctx.conn, "SELECT name FROM lb_vendors WHERE id=?", (p["vendor_id"],))["name"]
    partners = [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_global_roles WHERE company_id=? AND role=?", (ctx.company_id, scope.MANAGING_PARTNER))]
    for wo, amount in extra:
        aid, now = db.new_id(), core.now()
        reference = _next_advance_ref(ctx, {"id": wo["site_id"], "code": wo["code"]})
        reason = "Unapproved payment found in Tally%s" % (", voucher " + p["voucher_no"] if p["voucher_no"] else "")
        ctx.conn.execute("""INSERT INTO lb_advances(id, company_id, site_id, wo_id, vendor_id, kind, reference, reason, amount, status, requested_by, requested_at,
                                                    paid_amount, pay_date, pay_ref, pay_marked_by, pay_marked_at, unapproved)
                            VALUES (?,?,?,?,?,2,?,?,?,'paid',?,?,?,?,?,?,?,1)""",
                         (aid, ctx.company_id, wo["site_id"], wo["id"], p["vendor_id"], reference, reason, inputs.db_num(amount), ctx.id, now, inputs.db_num(amount), p["pay_date"], ref, ctx.id, now))
        paylog.allocate(ctx, p["id"], paylog.ADVANCE, aid, amount)
        core.log(ctx.conn, "lb_wo", wo["id"], ctx.id, "Unapproved payment recorded", "%s, Rs. %s paid on %s" % (reference, core.inr(amount), inputs.nice_date(p["pay_date"])))
        core.emit(ctx, "labour.advance.unapproved", "lb_advance", aid, ctx.id, ctx.company_id, reference=reference, wo=wo["number"], amount=float(amount), voucher=p["voucher_no"])
        core.notify(ctx.conn, partners, "Unapproved payment: Rs. %s was paid to %s on %s without an approval (%s)" % (core.inr(amount), vendor, wo["number"], reference),
                    "#/labour/work-orders/" + wo["id"], skip=ctx.id)
    ctx.conn.execute("UPDATE lb_tally_payments SET status='matched', review_note=NULL, resolved_by=?, resolved_at=? WHERE id=?", (ctx.id, core.now(), p["id"]))
    return overview(ctx)


def not_labour(ctx: Ctx, payment_id, remarks=None) -> dict:
    acc.need(acc.load(ctx), scope.PAY_MARK_PAID, what="resolve a payment")
    p = _payment(ctx, payment_id)
    if p["status"] != paylog.REVIEW:
        raise RuleError("This payment is not waiting for review")
    if paylog.allocated(ctx, p["id"]) > 0:
        raise RuleError("Part of this payment is allocated. Reverse that first.")
    note = inputs.text(remarks, "Remarks", 300)
    ctx.conn.execute("UPDATE lb_tally_payments SET status='not_labour', review_note=?, resolved_by=?, resolved_at=? WHERE id=?", (note, ctx.id, core.now(), p["id"]))
    core.emit(ctx, "labour.tally.not_labour", "lb_tally_payment", p["id"], ctx.id, ctx.company_id, voucher=p["voucher_no"], amount=float(p["amount"]), remarks=note)
    return overview(ctx)


def reopen(ctx: Ctx, payment_id) -> dict:
    """A payment marked "not a labour payment" by mistake goes back to "Needs review"."""
    acc.need(acc.load(ctx), scope.PAY_MARK_PAID, what="resolve a payment")
    p = _payment(ctx, payment_id)
    if p["status"] != paylog.NOT_LABOUR:
        raise RuleError("Only a payment marked as not a labour payment can be brought back")
    ctx.conn.execute("UPDATE lb_tally_payments SET status='review', review_note='Brought back for review', resolved_by=NULL, resolved_at=NULL WHERE id=?", (p["id"],))
    return overview(ctx)


def reverse(ctx: Ctx, allocation_id, remarks) -> dict:
    """A wrong allocation is taken back with a reason. The payment returns to "Needs review" to be allocated again."""
    acc.need(acc.load(ctx), scope.PAY_MARK_PAID, what="reverse an allocation")
    al = db.row(ctx.conn, """SELECT a.*, p.status pay_status, p.id pid FROM lb_tally_allocations a JOIN lb_tally_payments p ON p.id=a.payment_id
                             WHERE a.id=? AND p.company_id=?""", (allocation_id if isinstance(allocation_id, str) else "", ctx.company_id))
    if not al:
        raise NotFound("Allocation not found")
    if al["reversed_at"]:
        raise RuleError("This allocation is already reversed")
    why = inputs.text(remarks, "A reason for the reversal", 300, required=True)
    ctx.conn.execute("UPDATE lb_tally_allocations SET reversed_by=?, reversed_at=?, reverse_reason=? WHERE id=?", (ctx.id, core.now(), why, al["id"]))
    _unpost(ctx, al["kind"], al["target_id"], _d(al["amount"]), why)
    ctx.conn.execute("UPDATE lb_tally_payments SET status='review', review_note=?, resolved_by=NULL, resolved_at=NULL WHERE id=? AND status='matched'", ("Allocation reversed: " + why, al["pid"]))
    return overview(ctx)


def rollback(ctx: Ctx, import_id, remarks) -> dict:
    """The administrator takes back a whole import: every allocation it made is reversed and its payments are set aside, so the file can be imported again.
    All or nothing: if one payment cannot be reversed (its advance is already recovered in a bill), nothing is."""
    a = acc.load(ctx)
    if not a.is_admin:
        raise Forbidden("Only the administrator can roll back an import")
    imp = db.row(ctx.conn, "SELECT * FROM lb_tally_imports WHERE id=? AND company_id=?", (import_id if isinstance(import_id, str) else "", ctx.company_id))
    if not imp:
        raise NotFound("Import not found")
    if imp["status"] != "posted":
        raise RuleError("This import is already rolled back")
    why = inputs.text(remarks, "A reason for the roll back", 300, required=True)
    now = core.now()
    for al in db.rows(ctx.conn, """SELECT a.* FROM lb_tally_allocations a JOIN lb_tally_payments p ON p.id=a.payment_id WHERE p.import_id=? AND a.reversed_at IS NULL""", (imp["id"],)):
        ctx.conn.execute("UPDATE lb_tally_allocations SET reversed_by=?, reversed_at=?, reverse_reason=? WHERE id=?", (ctx.id, now, "Import rolled back: " + why, al["id"]))
        _unpost(ctx, al["kind"], al["target_id"], _d(al["amount"]), "Import rolled back: " + why)
    ctx.conn.execute("UPDATE lb_tally_payments SET status='rolled_back', resolved_by=?, resolved_at=? WHERE import_id=?", (ctx.id, now, imp["id"]))
    ctx.conn.execute("UPDATE lb_tally_imports SET status='rolled_back', rolled_back_by=?, rolled_back_at=?, rollback_reason=? WHERE id=?", (ctx.id, now, why, imp["id"]))
    core.emit(ctx, "labour.tally.rolled_back", "lb_tally_import", imp["id"], ctx.id, ctx.company_id, filename=imp["filename"], reason=why)
    accounts = [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_global_roles WHERE company_id=? AND role=?", (ctx.company_id, scope.ACCOUNTS))]
    core.notify(ctx.conn, accounts + [imp["imported_by"]], "The Tally import of %s was rolled back: %s" % (inputs.nice_date((core.to_ist(imp["imported_at"]) or core.ist()).date().isoformat()), why),
                "#/labour/tally", skip=ctx.id)
    return overview(ctx)


# ------------------------------------------------------------------ reading
def _import_out(ctx: Ctx, r: dict) -> dict:
    return {"id": r["id"], "source": r["source"], "filename": r["filename"] or ("Keyed by hand" if r["source"] == "manual" else None), "row_count": r["row_count"],
            "rows_matched": r["rows_matched"], "rows_review": r["rows_review"], "rows_ignored": r["rows_ignored"], "rows_duplicate": r["rows_duplicate"], "status": r["status"],
            "status_name": "Posted" if r["status"] == "posted" else "Rolled back", "imported_by_name": _name(ctx, r["imported_by"]), "imported_at": r["imported_at"],
            "rolled_back_by_name": _name(ctx, r["rolled_back_by"]), "rolled_back_at": r["rolled_back_at"], "rollback_reason": r["rollback_reason"],
            "ignored_rows": json.loads(r["ignored_rows"] or "[]")}


def last_import(ctx: Ctx) -> dict | None:
    r = db.row(ctx.conn, "SELECT * FROM lb_tally_imports WHERE company_id=? AND source='file' ORDER BY imported_at DESC LIMIT 1", (ctx.company_id,))
    if not r:
        return None
    out = _import_out(ctx, r)
    out.pop("ignored_rows")
    return out


def _target_ref(ctx: Ctx, kind: str, target_id: str) -> str:
    table, column = {paylog.ADVANCE: ("lb_advances", "reference"), paylog.BILL: ("lb_bills", "number"), paylog.SD_RELEASE: ("lb_sd_releases", "reference")}[kind]
    r = db.row(ctx.conn, "SELECT %s ref FROM %s WHERE id=?" % (column, table), (target_id,))
    return r["ref"] if r else ""


def _payment_out(ctx: Ctx, p: dict, vendors: dict) -> dict:
    allocs = db.rows(ctx.conn, "SELECT * FROM lb_tally_allocations WHERE payment_id=? ORDER BY created_at", (p["id"],))
    live = sum((_d(x["amount"]) for x in allocs if not x["reversed_at"]), ZERO)
    v = vendors.get(p["vendor_id"])
    return {"id": p["id"], "source": p["source"], "source_name": {"import": "Tally import", "manual": "Keyed by hand", "screen": "Record payment button"}[p["source"]],
            "pay_date": p["pay_date"], "voucher_no": p["voucher_no"], "ledger_name": p["ledger_name"], "amount": float(p["amount"]), "project_code": p["project_code"],
            "vendor_id": p["vendor_id"], "vendor": v["name"] if v else None, "mis_reference": p["mis_reference"], "bank_reference": p["bank_reference"], "narration": p["narration"],
            "status": p["status"], "status_name": paylog.STATUS_NAMES[p["status"]], "review_note": p["review_note"], "unallocated": float(_d(p["amount"]) - live),
            "allocations": [{"id": x["id"], "kind": x["kind"], "kind_name": KIND_NAMES[x["kind"]], "reference": _target_ref(ctx, x["kind"], x["target_id"]), "amount": float(x["amount"]),
                             "reversed": bool(x["reversed_at"]), "reverse_reason": x["reverse_reason"], "reversed_by_name": _name(ctx, x["reversed_by"])} for x in allocs]}


def overview(ctx: Ctx) -> dict:
    """The Tally import page: payments waiting for review (with what each could pay), the recent payments and the import log."""
    a = acc.load(ctx)
    acc.need(a, scope.TALLY_VIEW, what="see Tally imports")
    vendors, sites = _lookups(ctx)
    review = [_payment_out(ctx, p, vendors) for p in db.rows(ctx.conn, "SELECT * FROM lb_tally_payments WHERE company_id=? AND status='review' ORDER BY pay_date, created_at", (ctx.company_id,))]
    options = {}
    for vid in {p["vendor_id"] for p in review}:
        options[vid] = {"payables": [{"kind": x["kind"], "id": x["id"], "reference": x["reference"], "type_name": x["type_name"], "project_code": sites[x["site_id"]]["code"],
                                      "wo_number": x["wo_number"], "amount": float(x["open"])} for x in payables(ctx, vid, with_part_paid=True)],
                        "work_orders": [{"id": w["id"], "number": w["number"], "status": w["status"]} for w in
                                        db.rows(ctx.conn, "SELECT id, number, status FROM lb_work_orders WHERE vendor_id=? AND status IN ('active', 'closed') ORDER BY number", (vid,))]}
    recent = [_payment_out(ctx, p, vendors) for p in db.rows(ctx.conn, "SELECT * FROM lb_tally_payments WHERE company_id=? AND status<>'review' ORDER BY created_at DESC LIMIT 200", (ctx.company_id,))]
    imports = [_import_out(ctx, r) for r in db.rows(ctx.conn, "SELECT * FROM lb_tally_imports WHERE company_id=? ORDER BY imported_at DESC LIMIT 50", (ctx.company_id,))]
    return {"review": review, "options": options, "payments": recent, "imports": imports, "columns": list(COLUMNS), "today": core.today().isoformat(),
            "vendors": [{"id": v["id"], "name": v["name"], "code": v["code"]} for v in sorted(vendors.values(), key=lambda x: x["name"].lower())],
            "projects": [{"id": s["id"], "code": s["code"], "name": s["name"]} for s in sorted(sites.values(), key=lambda x: (x["code"] or ""))],
            "can": {"import": a.can(scope.PAY_MARK_PAID), "rollback": a.is_admin}}


# ------------------------------------------------------------------ one work order: its money at a glance and every payment made on it
def work_order_money(ctx: Ctx, wo_id) -> dict:
    """The money position of a work order and every payment made on it, oldest first: weekly advances, ad hoc advances, bill
    payments and SD releases, each with its date, references and amount, and a running total."""
    a = acc.load(ctx)
    wo = db.row(ctx.conn, """SELECT w.id, w.number, w.site_id, r.value FROM lb_work_orders w JOIN lb_wo_revisions r ON r.id=w.current_revision_id
                             WHERE w.id=? AND w.company_id=?""", (wo_id if isinstance(wo_id, str) else "", ctx.company_id))
    if not wo:
        raise NotFound("Work order not found")
    acc.need(a, scope.PAY_VIEW, wo["site_id"], "see payments")
    items = {}                                                  # (kind, id) -> what was paid for, and how much the record itself says is paid
    for r in db.rows(ctx.conn, "SELECT * FROM lb_advances WHERE wo_id=? AND status='paid'", (wo["id"],)):
        kind = "Unapproved payment" if r["unapproved"] else ("Weekly advance" if r["kind"] == 1 else "Ad hoc advance")
        items[(paylog.ADVANCE, r["id"])] = {"type_name": kind, "reference": r["reference"], "paid": _d(r["paid_amount"]), "pay_date": r["pay_date"], "pay_ref": r["pay_ref"],
                                            "href": "#/labour/payments/" + r["list_id"] if r["list_id"] else None}
    for r in db.rows(ctx.conn, "SELECT * FROM lb_bills WHERE wo_id=? AND status='approved' AND paid_amount>0", (wo["id"],)):
        items[(paylog.BILL, r["id"])] = {"type_name": "Bill payment", "reference": r["number"], "paid": _d(r["paid_amount"]), "pay_date": r["pay_date"], "pay_ref": r["pay_ref"],
                                         "href": "#/labour/bills/" + r["id"]}
    for r in db.rows(ctx.conn, "SELECT * FROM lb_sd_releases WHERE wo_id=? AND status='paid'", (wo["id"],)):
        items[(paylog.SD_RELEASE, r["id"])] = {"type_name": "SD release", "reference": r["reference"], "paid": _d(r["paid_amount"]), "pay_date": r["pay_date"], "pay_ref": r["pay_ref"], "href": None}
    rows, seen = [], {}
    for al in db.rows(ctx.conn, """SELECT a.kind, a.target_id, a.amount, p.pay_date, p.voucher_no, p.bank_reference, p.source, p.created_at FROM lb_tally_allocations a
                                   JOIN lb_tally_payments p ON p.id=a.payment_id WHERE p.company_id=? AND a.reversed_at IS NULL ORDER BY p.pay_date, p.created_at""", (ctx.company_id,)):
        it = items.get((al["kind"], al["target_id"]))
        if not it:
            continue
        seen[(al["kind"], al["target_id"])] = seen.get((al["kind"], al["target_id"]), ZERO) + _d(al["amount"])
        rows.append({"pay_date": al["pay_date"], "type_name": it["type_name"], "reference": it["reference"], "voucher_no": al["voucher_no"], "bank_reference": al["bank_reference"],
                     "source_name": {"import": "Tally import", "manual": "Keyed by hand", "screen": "Marked paid"}[al["source"]], "amount": float(al["amount"]), "href": it["href"]})
    for key, it in items.items():                               # paid before the payment register existed: shown from the record itself
        rest = it["paid"] - seen.get(key, ZERO)
        if rest > 0:
            rows.append({"pay_date": it["pay_date"], "type_name": it["type_name"], "reference": it["reference"], "voucher_no": None, "bank_reference": it["pay_ref"], "source_name": "Marked paid",
                         "amount": float(rest), "href": it["href"]})
    rows.sort(key=lambda r: (r["pay_date"] or "", r["reference"]))
    total = ZERO
    for r in rows:
        total += _d(r["amount"])
        r["paid_total"] = float(total)
    billed = _d(db.row(ctx.conn, "SELECT COALESCE(SUM(gross_amount), 0) g FROM lb_bills WHERE wo_id=? AND status='approved'", (wo["id"],))["g"])
    adv = db.row(ctx.conn, "SELECT COALESCE(SUM(paid_amount), 0) p, COALESCE(SUM(recovered_amount), 0) r FROM lb_advances WHERE wo_id=? AND status='paid'", (wo["id"],))
    sd = db.row(ctx.conn, "SELECT COALESCE(SUM(sd_amount), 0) s FROM lb_bills WHERE wo_id=? AND status='approved'", (wo["id"],))
    rel = db.row(ctx.conn, "SELECT COALESCE(SUM(CASE WHEN status='paid' THEN paid_amount ELSE amount END), 0) s FROM lb_sd_releases WHERE wo_id=? AND status IN ('approved', 'paid')", (wo["id"],))
    to_pay = sum((p["open"] for p in payables(ctx) if p["wo_id"] == wo["id"]), ZERO)
    by_type: dict = {}
    for r in rows:
        by_type[r["type_name"]] = by_type.get(r["type_name"], 0) + r["amount"]
    return {"wo_id": wo["id"], "number": wo["number"], "payments": rows,
            "summary": {"wo_value": float(wo["value"]), "billed_total": float(billed), "paid_total": float(total), "advance_outstanding": float(_d(adv["p"]) - _d(adv["r"])),
                        "to_pay": float(to_pay), "sd_outstanding": float(_d(sd["s"]) - _d(rel["s"])), "by_type": [{"type_name": k, "amount": v} for k, v in by_type.items()]}}


def waiting(ctx: Ctx) -> list[dict]:
    """For Accounts: payments from Tally that could not be matched and wait to be resolved."""
    a = acc.for_member(ctx, ctx.id)
    if not a.can(scope.PAY_MARK_PAID):
        return []
    r = db.row(ctx.conn, "SELECT COUNT(*) n, COALESCE(SUM(amount), 0) s FROM lb_tally_payments WHERE company_id=? AND status='review'", (ctx.company_id,))
    if not r["n"]:
        return []
    return [{"kind": "Tally payments to review", "number": "%d payment%s" % (r["n"], "" if r["n"] == 1 else "s"), "what": "Not matched to a payable yet", "who": "",
             "value": float(r["s"]), "href": "#/labour/tally"}]
