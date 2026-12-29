"""Printed documents of the labour module. Phase 1: the work order and the Daily Labour Report.

The letterhead, boxes, tables and page footer are the application's own (app/pdfdocs.py), so a work
order looks like every other document the company issues. That file's helpers are private to it;
they are imported in this one place only, and tests/labour/test_pdf.py fails if one of them changes.
"""
from __future__ import annotations

from reportlab.lib.units import mm
from reportlab.platypus import Spacer

from .. import core, db, pdfdocs
from ..core import Ctx, Forbidden
from ..domain.model import RuleError
from ..pdfdocs import P, W, fdate, inr, num, rupees_in_words
from . import access as acc
from . import attendance, bills, dlr, payments, work_orders
from .rules import scope
from .rules import wo_state as ws


def work_order_pdf(ctx: Ctx, wo_id: str) -> tuple[bytes, str]:
    """The work order as a PDF for the vendor to sign, and the name to save it under.

    Not given to anyone who may not see money: a work order with its rates blanked would look like a
    real document with nothing in it."""
    a = acc.load(ctx)
    d = work_orders.get_work_order(ctx, wo_id)                # also checks the caller may see it
    if "value" not in d:
        raise Forbidden("The printed work order is not available for your role")
    co = pdfdocs._company(ctx)
    office = pdfdocs._site_office(ctx.conn, d["site_id"])
    vendor = db.row(ctx.conn, "SELECT * FROM lb_vendors WHERE id=?", (d["vendor_id"],))
    site = db.row(ctx.conn, "SELECT name, location, client FROM sites WHERE id=?", (d["site_id"],))
    number = d["number"] or "DRAFT"
    story = [pdfdocs._po_header(co, office), P("LABOUR WORK ORDER", "title")]
    if d["status"] != ws.ACTIVE:
        story.append(P("%s: not an approved work order" % ws.STATUS_NAMES[d["shown_status"]].upper(), "bold"))
        story.append(Spacer(1, 2 * mm))
    order = pdfdocs._box("Work order", [("Number", number), ("Date", fdate(d["wo_date"])), ("Revision", "R%d" % d["revision_no"]),
                                        ("Work head", d["work_head"]), ("Start date", fdate(d["start_date"])),
                                        ("Valid until", fdate(d["expiry_date"]) + (" (%d months)" % d["validity_months"] if d["validity_months"] else "") if d["expiry_date"] else "")], W / 2 - 2 * mm)
    party = pdfdocs._box("Vendor", [("Name", vendor["name"]), ("Code", vendor["code"]), ("Contact", vendor["contact_person"]), ("Mobile", vendor["mobile"]),
                                    ("Address", vendor["address"]), ("PAN", vendor["pan"]), ("GSTIN", vendor["gstin"])], W / 2 - 2 * mm)
    story += [pdfdocs._pair(order, party), Spacer(1, 3 * mm),
              pdfdocs._box("Project", [("Project", "%s (%s)" % (site["name"], d["project_code"])), ("Location", site["location"]), ("Client", site["client"]),
                                       ("Project manager in charge", d["in_charge_name"])], W), Spacer(1, 3 * mm)]
    rows = [[str(n), "%s\n%s%s" % (i["name"], ws.BASIS_NAMES[i["basis"]], " · one man-day is %d hours" % i["hours_per_day"] if i.get("hours_per_day") else ""), i["unit"], num(i["quantity"]), inr(i["rate"]), inr(i["amount"])]
            for n, i in enumerate(d["items"], 1)]
    head = [("#", False), ("Item", False), ("Unit", False), ("Quantity", True), ("Rate (Rs.)", True), ("Amount (Rs.)", True)]
    story += [pdfdocs._table(head, rows, [9 * mm, W - 9 * mm - 20 * mm - 26 * mm - 28 * mm - 32 * mm, 20 * mm, 26 * mm, 28 * mm, 32 * mm]), Spacer(1, 2 * mm),
              P("Work order value: Rs. %s" % inr(d["value"]), "bold"), P("In words: " + rupees_in_words(d["value"]), "body"), Spacer(1, 3 * mm),
              pdfdocs._box("Commercial terms", [("Expected deployment strength", "%s workers" % d["expected_strength"] if d["expected_strength"] is not None else ""),
                                                ("Weekly advance per person", "Rs. %s" % inr(d["weekly_advance_per_person"]) if d["weekly_advance_per_person"] is not None else ""),
                                                ("Security deposit held from every bill", "%s%%" % num(d["sd_pct"]) if d["sd_pct"] is not None else "")], W)]
    if d["gst"]:
        story += [Spacer(1, 3 * mm), pdfdocs._box("GST", [("Company GSTIN", d["gst"]["company_gstin"] or "Not set"), ("Vendor GSTIN", d["gst"]["vendor_gstin"] or "Not set"),
                                                          ("Vendor GST rate", "%g%% (charged on the bill)" % d["gst"]["rate"])], W)]
    if d["terms"]:
        story += [Spacer(1, 3 * mm), P("NOTES", "label"), P(d["terms"], "body")]
    approved = db.rows(ctx.conn, "SELECT revision_no, approved_at, approved_by, reason FROM lb_wo_revisions WHERE wo_id=? AND status IN ('approved', 'superseded') ORDER BY revision_no", (d["id"],))
    if approved:
        name = lambda m: ctx.members[m].name if m in ctx.members else ""
        story += [Spacer(1, 4 * mm), P("REVISION HISTORY", "label"),
                  pdfdocs._table([("Revision", False), ("Date", False), ("Reason", False), ("Approved by", False)],
                                 [["R%d" % r["revision_no"], fdate(r["approved_at"]), r["reason"] or ("Original work order" if r["revision_no"] == 0 else ""), name(r["approved_by"])] for r in approved],
                                 [20 * mm, 28 * mm, W - 20 * mm - 28 * mm - 50 * mm, 50 * mm])]
    story += [Spacer(1, 14 * mm),
              pdfdocs._pair(pdfdocs._box("For %s" % co["name"], _approval_rows(d) + [
                                                                ("Signature", " \n ")], W / 2 - 2 * mm),
                            pdfdocs._box("Accepted by the vendor", [("Name", " "), ("Signature and date", " \n ")], W / 2 - 2 * mm))]
    return pdfdocs._build("Work order " + number, story, pdfdocs._stamp()), "Work-order-" + number.replace("/", "-")


def _approval_rows(d: dict) -> list:
    """Name and designation of who approved the order, or of who is to approve it."""
    ap = d["approver"]
    who = "%s, %s" % (ap["name"], ap["designation"]) if ap else ""
    if d["status"] in (ws.ACTIVE, ws.CLOSED):
        return [("Approved by", "%s\n%s" % (who, pdfdocs.fdatetime(d["decided_at"])))]
    return [("Approved by", "Not approved yet")] + ([("To be approved by", who)] if who else [])


def _n(x) -> str:
    """A man-day figure without a trailing .0, and nothing at all for zero."""
    return "" if not x else ("%g" % x)


def _cell(c) -> str:
    """Own workers, then those on daily wages: "8", "8 + 3 DW" or "3 DW"."""
    if not c:
        return ""
    return " + ".join(x for x in (_n(c["prw"]), _n(c["nmr"]) + " DW" if c["nmr"] else "") if x)


def _people(ln: dict) -> str:
    """One line of an entry in people, not man-days: "Carpenter 6 full, 2 half; daily wage 1 full; overtime 3 h"."""
    def part(full, half):
        return ", ".join(x for x in ("%d full" % full if full else "", "%d half" % half if half else "") if x)
    own, dw = part(ln["prw_full"], ln["prw_half"]), part(ln["nmr_full"], ln["nmr_half"])
    bits = [own] if own else []
    if dw:
        bits.append("daily wage " + dw)
    if ln.get("nmr_ot_hours"):
        bits.append("overtime %s h" % _n(float(ln["nmr_ot_hours"])))
    return "%s %s" % (ln["name"], "; ".join(bits))


def dlr_pdf(ctx: Ctx, site_id, day) -> tuple[bytes, str]:
    """The Daily Labour Report of one project and date. Headcounts only: it carries no money."""
    a = acc.load(ctx)
    site = attendance._site(ctx, site_id)
    acc.need(a, scope.DLR_VIEW, site["id"], "print the daily labour report")
    d = attendance.parse_day(day)
    if d > core.today():
        raise RuleError("There is no labour report for a date that has not come yet")
    r = dlr.report(ctx, site, d)
    co = pdfdocs._company(ctx)
    story = [pdfdocs._po_header(co, pdfdocs._site_office(ctx.conn, site["id"])), P("DAILY LABOUR REPORT", "title")]
    status = r["status_name"] + (": " + r["no_work_reason_name"] if r["shown_status"] == "no_work" and r["no_work_reason_name"] else "")
    story += [pdfdocs._pair(pdfdocs._box("Report", [("Project", "%s (%s)" % (site["name"], site["code"])), ("Date", fdate(d.isoformat())), ("Status", status)], W / 2 - 2 * mm),
                            pdfdocs._box("Signed off", [("Entered by", ", ".join(r["entered_by"])), ("Confirmed by", ", ".join(r["confirmed_by"])),
                                                        ("Approved on", pdfdocs.fdatetime(r["approved_at"]) if r["approved_at"] else "Not approved yet")], W / 2 - 2 * mm)), Spacer(1, 3 * mm)]
    if r["shown_status"] == "no_work":
        story.append(P("No work on this date. %s" % (r["no_work_note"] or ""), "body"))
    cats = r["categories"]
    cell = _cell
    cw = min(18 * mm, (W - 62 * mm - 20 * mm) / max(1, len(cats)))
    widths = [W - cw * len(cats) - 20 * mm] + [cw] * len(cats) + [20 * mm]
    head = [("Vendor and work head", False)] + [(c["name"], True) for c in cats] + [("Man-days", True)]

    def block(title, groups):
        if not groups:
            return []
        rows = [["%s\n%s%s" % (g["vendor"], g["work_head"], (" · " + g["number"] if g["number"] else "") + ("\nOvertime %s h" % _n(g["ot_hours"]) if g["ot_hours"] else ""))] + [cell(g["cells"].get(c["id"])) for c in cats] + [_n(g["man_days"]) or "0"] for g in groups]
        return [P(title, "label"), pdfdocs._table(head, rows, widths), Spacer(1, 3 * mm)]

    story += block("LABOUR ON SITE (DW = on daily wages)", r["rows"]) + block("PROVISIONAL (NO WORK ORDER YET)", r["provisional_rows"])
    if r["rows"] or r["provisional_rows"]:
        t = r["totals"]
        story += [pdfdocs._table(head, [["Project total"] + [cell(t["cells"].get(c["id"])) for c in cats] + [_n(t["man_days"]) or "0"]], widths), Spacer(1, 1 * mm),
                  P("Own workers: %s man-days. Daily wage: %s man-days. Overtime: %s hours. People on site: %d." % (_n(t["man_days_prw"]) or "0", _n(t["man_days_nmr"]) or "0", _n(t["ot_hours"]) or "0", t["headcount"]), "body"),
                  Spacer(1, 3 * mm), P("DEPLOYMENT CHECK", "label"),
                  pdfdocs._table([("Vendor", False), ("Expected strength", True), ("On site", True), ("Shortfall", True)],
                                 [[g["vendor"], "" if g["expected_strength"] is None else str(g["expected_strength"]), str(g["headcount"]), str(g["shortfall"]) if g["shortfall"] else ""] for g in r["rows"]],
                                 [W - 3 * 30 * mm, 30 * mm, 30 * mm, 30 * mm]), Spacer(1, 3 * mm), P("WHO ENTERED WHAT", "label")]
        rows = []
        for g in r["rows"] + r["provisional_rows"]:
            for e in g["entries"]:
                who = e["engineer_name"] or ""
                if e["on_behalf_of_name"]:
                    who += " (entered by %s)" % e["entered_by_name"]
                what = "No labour today" if e["no_labour"] else ", ".join(_people(ln) for ln in e["lines"])
                notes = " ".join(x for x in (e["activity_note"], ("Daily wage for: " + e["nmr_purpose"]) if e["nmr_purpose"] else None) if x)
                rows.append([g["vendor"] + (" (provisional)" if g["provisional"] else ""), who, what, notes])
        story.append(pdfdocs._table([("Vendor", False), ("Site engineer", False), ("Count", False), ("Location / activity", False)], rows, [38 * mm, 38 * mm, 50 * mm, W - 126 * mm]))
    done = [v for v in r["revisions"] if v["status"] == "approved"]
    if done:
        story += [Spacer(1, 3 * mm), P("REVISIONS", "label"),
                  pdfdocs._table([("Revision", False), ("Vendor", False), ("Reason", False), ("Entered by", False), ("Approved by", False)],
                                 [["R%d" % v["revision_no"], v["vendor"], v["reason"], v["entered_by_name"] or "", "%s, %s" % (v["decided_by_name"] or "", pdfdocs.fdatetime(v["decided_at"]))] for v in done],
                                 [18 * mm, 36 * mm, W - 18 * mm - 36 * mm - 36 * mm - 50 * mm, 36 * mm, 50 * mm])]
    return pdfdocs._build("Daily labour report %s %s" % (site["code"], d.isoformat()), story, pdfdocs._stamp()), "DLR-%s-%s" % (site["code"], d.isoformat())


# ------------------------------------------------------------------ the weekly payment list, for Accounts
def _payment_rows(ctx: Ctx, list_id) -> tuple[dict, bool, dict]:
    """The list, whether this person may be given bank details, and the bank details by vendor."""
    a = acc.load(ctx)
    d = payments.get_list(ctx, list_id)                      # checks the caller may see it
    if d["status"] != "approved":
        raise RuleError("The payment list is printed after its final approval")
    bank = {}
    if a.sees_bank_details():
        for v in db.rows(ctx.conn, "SELECT id, bank_account_name, bank_account_no, bank_ifsc, bank_name FROM lb_vendors WHERE company_id=?", (ctx.company_id,)):
            bank[v["id"]] = v
    return d, a.sees_bank_details(), bank


def payment_list_pdf(ctx: Ctx, list_id) -> tuple[bytes, str]:
    d, with_bank, bank = _payment_rows(ctx, list_id)
    co = pdfdocs._company(ctx)
    story = [pdfdocs._po_header(co, pdfdocs._site_office(ctx.conn, d["site_id"])), P("WEEKLY LABOUR PAYMENT LIST", "title"),
             pdfdocs._pair(pdfdocs._box("List", [("Number", d["number"]), ("Project", "%s (%s)" % (d["project_name"], d["project_code"])),
                                                 ("Period", "%s to %s" % (fdate(d["period_from"]), fdate(d["period_to"])))], W / 2 - 2 * mm),
                           pdfdocs._box("Approved", [("Prepared by", d["created_by_name"] or ""), ("Project manager", "%s, %s" % (d["pm_approved_by_name"] or "", pdfdocs.fdatetime(d["pm_approved_at"]))),
                                                     ("Final approval", "%s, %s" % (d["approved_by_name"] or "", pdfdocs.fdatetime(d["approved_at"])))], W / 2 - 2 * mm)), Spacer(1, 3 * mm)]
    rows, bill_rows = [], []
    for r in d["rows"]:
        b = bank.get(r["vendor_id"]) or {}
        pay_to = "\n".join(x for x in (b.get("bank_account_name"), b.get("bank_account_no"), " ".join(x for x in (b.get("bank_ifsc"), b.get("bank_name")) if x)) if x) if with_bank else ""
        tail = (pay_to or ("Bank details not set" if with_bank else "")) + ("\n" + (r["hold_reason"] or r["remarks"]) if (r["hold_reason"] or r["remarks"]) else "")
        who = "%s\n%s · %s" % (r["vendor"], r["work_head"], r["number"])
        if r.get("kind") == "bill":
            bill_rows.append([r["bill_number"], who, num(r["man_days"]) + (" + %s h" % num(r["ot_hours"]) if r["ot_hours"] else ""), inr(r["gross_amount"]),
                              "On hold" if r["hold"] else inr(r["payable"]), tail])
        else:
            rows.append([r["payment_ref"], who, num(r["man_days"]), inr(r["recommended_amount"]), "On hold" if r["hold"] else inr(r["payable"]), tail])
    last = "Pay to / remarks" if with_bank else "Remarks"
    widths = [28 * mm, 46 * mm, 16 * mm, 24 * mm, 24 * mm, W - 138 * mm]
    if rows:
        story += [P("ADVANCES", "label"), pdfdocs._table([("Payment ref", False), ("Vendor and work order", False), ("Man-days", True), ("Recommended (Rs.)", True), ("To pay (Rs.)", True), (last, False)], rows, widths),
                  P("Advances: Rs. %s" % inr(d["advance_total"]), "body"), Spacer(1, 3 * mm)]
    if bill_rows:
        story += [P("WEEKLY BILLS OF DAILY-WAGE VENDORS", "label"),
                  pdfdocs._table([("Bill", False), ("Vendor and work order", False), ("Daily wage", True), ("Bill value (Rs.)", True), ("To pay (Rs.)", True), (last, False)], bill_rows, widths),
                  P("Weekly bills: Rs. %s" % inr(d["bill_total"]), "body"), Spacer(1, 3 * mm)]
    story += [P("Total to pay: Rs. %s" % inr(d["list_total"]), "bold"), P("In words: " + rupees_in_words(d["list_total"]), "body"), Spacer(1, 2 * mm),
              P("An advance is paid against the vendor's work order and is recovered from its bills. A weekly bill is the net payable of the bill named, after security deposit, TDS and recoveries. "
                "Quote the payment reference or the bill number in the bank narration.", "small")]
    return pdfdocs._build("Weekly payment list " + d["number"], story, pdfdocs._stamp()), "Payment-list-" + d["number"].replace("/", "-")


def payment_list_xlsx(ctx: Ctx, list_id) -> tuple[bytes, str]:
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font
    d, with_bank, bank = _payment_rows(ctx, list_id)
    wb = Workbook()
    sh = wb.active
    sh.title = "Payment list"
    sh.append(["Weekly labour payment list %s" % d["number"]]); sh["A1"].font = Font(bold=True, size=13)
    sh.append(["Project", "%s (%s)" % (d["project_name"], d["project_code"]), "", "Period", "%s to %s" % (d["period_from"], d["period_to"])])
    sh.append(["Final approval", d["approved_by_name"], "", "Approved on", (d["approved_at"] or "")[:10]]); sh.append([])
    head = ["Payment ref", "Vendor code", "Vendor", "Work order", "Work head", "Man-days", "Persons", "Rate per person", "Recommended", "To pay", "Hold", "Remarks"]
    if with_bank:
        head += ["Account holder", "Account number", "IFSC", "Bank"]
    head.append("Type")                                           # last, so the columns Accounts already uses stay where they were
    sh.append(head)
    for c in sh[5]:
        c.font = Font(bold=True)
    for r in d["rows"]:
        is_bill = r.get("kind") == "bill"                         # a weekly bill: the reference is the bill number, the amount its net payable
        line = [r["payment_ref"], r["vendor_code"], r["vendor"], r["number"], r["work_head"], r["man_days"], "" if is_bill else r["persons"], "" if is_bill else r["rate_per_person"],
                r["recommended_amount"], r["payable"], "Hold" if r["hold"] else "", r["hold_reason"] or r["remarks"] or ""]
        if with_bank:
            b = bank.get(r["vendor_id"]) or {}
            line += [b.get("bank_account_name") or "", b.get("bank_account_no") or "", b.get("bank_ifsc") or "", b.get("bank_name") or ""]
        line.append("Weekly bill" if is_bill else "Advance")
        sh.append(line)
    sh.append(["Total", "", "", "", "", "", "", "", "", d["list_total"]])
    for c in sh[sh.max_row]:
        c.font = Font(bold=True)
    for col, w in zip("ABCDEFGHIJKLMNOPQ", (20, 12, 28, 16, 18, 10, 9, 14, 14, 14, 8, 30, 24, 20, 14, 22, 12)):
        sh.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), "Payment-list-" + d["number"].replace("/", "-")


# ------------------------------------------------------------------ the RA bill, for the vendor's signature
def bill_pdf(ctx: Ctx, bill_id) -> tuple[bytes, str]:
    d = bills.get_bill(ctx, bill_id)                          # checks the caller may see it
    co = pdfdocs._company(ctx)
    c, pos = d["computation"], d["position"]
    story = [pdfdocs._po_header(co, pdfdocs._site_office(ctx.conn, d["site_id"])), P("RUNNING ACCOUNT BILL" + (" (FINAL)" if d["is_final"] else ""), "title")]
    if d["status"] != "approved":
        story += [P("%s: not an approved bill" % d["status_name"].upper(), "bold"), Spacer(1, 2 * mm)]
    story += [pdfdocs._pair(pdfdocs._box("Bill", [("Number", d["number"]), ("Date", fdate(d["doc_date"])), ("Period", "%s to %s" % (fdate(d["period_from"]), fdate(d["period_to"]))),
                                                  ("Project", "%s (%s)" % (d["project_name"], d["project_code"]))], W / 2 - 2 * mm),
                            pdfdocs._box("Vendor", [("Name", "%s (%s)" % (d["vendor"], d["vendor_code"])), ("Work order", d["wo_number"]),
                                                    ("Vendor invoice", " ".join(x for x in (d["vendor_invoice_no"], fdate(d["vendor_invoice_date"]) if d["vendor_invoice_date"] else None) if x))], W / 2 - 2 * mm)),
              Spacer(1, 3 * mm), P("PART A: WORK ORDER ITEMS", "label")]
    head = [("Item", False), ("Unit", False), ("Rate", True), ("Till previous", True), ("This bill", True), ("Cumulative", True), ("Amount this bill", True)]
    widths = [W - 20 * mm - 22 * mm - 3 * 20 * mm - 30 * mm, 20 * mm, 22 * mm, 20 * mm, 20 * mm, 20 * mm, 30 * mm]
    story.append(pdfdocs._table(head, [[ln["description"], ln["unit"] or "", inr(ln["rate"]), num(ln["previous_quantity"]), num(ln["quantity"]), num(ln["cumulative_quantity"]), inr(ln["amount"])]
                                       for ln in d["lines"]], widths))
    for title, rows in (("PART B: EXTRA ITEMS", d["extras"]), ("PART C: RATE DIFFERENCE", d["rate_differences"])):
        if rows:
            story += [Spacer(1, 3 * mm), P(title, "label"),
                      pdfdocs._table([("Item", False), ("Unit", False), ("Quantity", True), ("Rate", True), ("Amount", True)],
                                     [["%s\n%s" % (x["description"], x["note"] or ""), x["unit"] or "", num(x["quantity"]), inr(x["rate"]), inr(x["amount"])] for x in rows],
                                     [W - 20 * mm - 24 * mm - 26 * mm - 30 * mm, 20 * mm, 24 * mm, 26 * mm, 30 * mm])]
    comp = [["A", "Gross value of work this bill", inr(c["gross_amount"])], ["B", "GST %s%%" % num(c["gst_rate"]), inr(c["gst_amount"])], ["C", "Bill total (A + B)", inr(c["bill_total"])],
            ["D", "Security deposit retained %s%%" % num(c["sd_pct"]), inr(c["sd_amount"])], ["E", "TDS %s%%" % num(c["tds_rate"]), inr(c["tds_amount"])],
            ["F", "Advance recovered", inr(c["recovery_amount"])], ["G", "Debit recoveries", inr(c["debit_amount"])]]
    net_label = "Recoverable from the vendor" if c["net_payable"] < 0 else "Net payable (C - D - E - F - G)"
    story += [Spacer(1, 3 * mm), P("BILL COMPUTATION", "label"),
              pdfdocs._table([("", False), ("", False), ("Rs.", True)], comp + [["", net_label, inr(abs(c["net_payable"]))]], [10 * mm, W - 10 * mm - 36 * mm, 36 * mm]),
              P("In words: " + rupees_in_words(abs(c["net_payable"])), "body")]
    if d["debits"]:
        story += [Spacer(1, 2 * mm), P("DEBITS", "label"),
                  pdfdocs._table([("Category", False), ("Remark", False), ("Amount", True)], [[x["category_name"], x["note"], inr(x["amount"])] for x in d["debits"]], [40 * mm, W - 70 * mm, 30 * mm])]
    if d["backup"]["rows"]:
        story += [Spacer(1, 3 * mm), P("ATTENDANCE BEHIND THE DAILY-WAGE LINES (FROM THE APPROVED DAILY LABOUR REPORTS)", "label"),
                  pdfdocs._table([("Date", False), ("Category", False), ("Full day", True), ("Half day", True), ("Man-days", True), ("Overtime (h)", True), ("Used for", False), ("Entered / confirmed", False)],
                                 [[fdate(x["day"]), x["category"], num(x["full_day"]), num(x["half_day"]), num(x["man_days"]), num(x["ot_hours"]) if x["ot_hours"] else "", x["purpose"] or "",
                                   "%s / %s" % (x["entered_by_name"] or "", x["confirmed_by_name"] or "")] for x in d["backup"]["rows"]]
                                 + [["Total", "", "", "", num(d["backup"]["man_days"]), num(d["backup"]["ot_hours"]) if d["backup"]["ot_hours"] else "", "%d day%s" % (d["backup"]["days"], "" if d["backup"]["days"] == 1 else "s"), ""]],
                                 [22 * mm, 26 * mm, 15 * mm, 15 * mm, 17 * mm, 19 * mm, W - 154 * mm, 40 * mm])]
    story += [Spacer(1, 3 * mm),
              pdfdocs._pair(pdfdocs._box("Work done on this work order", [("Till previous bill", "Rs. " + inr(pos["work_previous"])), ("This bill", "Rs. " + inr(pos["work_this"])),
                                                                          ("Cumulative", "Rs. " + inr(pos["work_cumulative"]))], W / 2 - 2 * mm),
                            pdfdocs._box("Advance and security deposit", [("Advance outstanding after this bill", "Rs. " + inr(pos["advance_after"])), ("SD held to date", "Rs. " + inr(pos["sd_held"])),
                                                                          ("SD released", "Rs. " + inr(pos["sd_released"])), ("SD outstanding", "Rs. " + inr(pos["sd_outstanding"]))], W / 2 - 2 * mm)),
              Spacer(1, 10 * mm),
              pdfdocs._pair(pdfdocs._box("For %s" % co["name"], [("Prepared by", d["submitted_by_name"] or d["created_by_name"] or ""), ("Certified by", d["certified_by_name"] or ""),
                                                                 ("Approved by", ("%s, %s" % (d["approved_by_name"], pdfdocs.fdatetime(d["approved_at"]))) if d["status"] == "approved" else "Not approved yet")], W / 2 - 2 * mm),
                            pdfdocs._box("Accepted by the vendor", [("Name", " "), ("Signature and date", " \n ")], W / 2 - 2 * mm))]
    return pdfdocs._build("RA bill " + d["number"], story, pdfdocs._stamp()), "RA-bill-" + d["number"].replace("/", "-")
