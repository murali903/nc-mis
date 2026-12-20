"""Printed documents of the labour module. Phase 1: the work order.

The letterhead, boxes, tables and page footer are the application's own (app/pdfdocs.py), so a work
order looks like every other document the company issues. That file's helpers are private to it;
they are imported in this one place only, and tests/labour/test_pdf.py fails if one of them changes.
"""
from __future__ import annotations

from reportlab.lib.units import mm
from reportlab.platypus import Spacer

from .. import core, db, pdfdocs
from ..core import Ctx, Forbidden
from ..pdfdocs import P, W, fdate, inr, num, rupees_in_words
from . import access as acc
from . import work_orders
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
    rows = [[str(n), "%s\n%s" % (i["name"], ws.BASIS_NAMES[i["basis"]]), i["unit"], num(i["quantity"]), inr(i["rate"]), inr(i["amount"])]
            for n, i in enumerate(d["items"], 1)]
    head = [("#", False), ("Item", False), ("Unit", False), ("Quantity", True), ("Rate (Rs.)", True), ("Amount (Rs.)", True)]
    story += [pdfdocs._table(head, rows, [9 * mm, W - 9 * mm - 20 * mm - 26 * mm - 28 * mm - 32 * mm, 20 * mm, 26 * mm, 28 * mm, 32 * mm]), Spacer(1, 2 * mm),
              P("Work order value: Rs. %s" % inr(d["value"]), "bold"), P("In words: " + rupees_in_words(d["value"]), "body"), Spacer(1, 3 * mm),
              pdfdocs._box("Commercial terms", [("Expected deployment strength", "%s workers" % d["expected_strength"] if d["expected_strength"] is not None else ""),
                                                ("Weekly advance per person", "Rs. %s" % inr(d["weekly_advance_per_person"]) if d["weekly_advance_per_person"] is not None else ""),
                                                ("Security deposit held from every bill", "%s%%" % num(d["sd_pct"]) if d["sd_pct"] is not None else "")], W)]
    if d["terms"]:
        story += [Spacer(1, 3 * mm), P("TERMS AND SCOPE", "label"), P(d["terms"], "body")]
    approved = db.rows(ctx.conn, "SELECT revision_no, approved_at, approved_by, reason FROM lb_wo_revisions WHERE wo_id=? AND status IN ('approved', 'superseded') ORDER BY revision_no", (d["id"],))
    if approved:
        name = lambda m: ctx.members[m].name if m in ctx.members else ""
        story += [Spacer(1, 4 * mm), P("REVISION HISTORY", "label"),
                  pdfdocs._table([("Revision", False), ("Date", False), ("Reason", False), ("Approved by", False)],
                                 [["R%d" % r["revision_no"], fdate(r["approved_at"]), r["reason"] or ("Original work order" if r["revision_no"] == 0 else ""), name(r["approved_by"])] for r in approved],
                                 [20 * mm, 28 * mm, W - 20 * mm - 28 * mm - 50 * mm, 50 * mm])]
    story += [Spacer(1, 14 * mm),
              pdfdocs._pair(pdfdocs._box("For %s" % co["name"], [("Approved by", d["decided_by_name"] or ""), ("Signature", " \n ")], W / 2 - 2 * mm),
                            pdfdocs._box("Accepted by the vendor", [("Name", " "), ("Signature and date", " \n ")], W / 2 - 2 * mm))]
    return pdfdocs._build("Work order " + number, story, pdfdocs._stamp()), "Work-order-" + number.replace("/", "-")
