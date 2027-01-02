"""Receipts (GRN) and local purchases."""
from __future__ import annotations

from decimal import Decimal

from . import bills, db, indents
import json

from .core import (rows_in, ids_in, text, inr, Ctx, Forbidden, add_involved, clean, emit, get_or_404, json_list, log, money2, need, next_lp_number, next_number,
                   notify, now, num, parse_date, qty3, req, setting, today)
from .domain import approvals, model
from .domain.hierarchy import chain_above, is_above
from .domain.model import RuleError

CONDITIONS = ("good", "partially_damaged", "damaged", "rejected")
# The rule (D13): good and partly damaged material is accepted and counts as received. Damaged and rejected
# material is not accepted: it stays outstanding on the order until the vendor replaces it.
ACCEPTED = ("good", "partially_damaged")


def _procurement(ctx: Ctx, extra=()) -> list:
    return [m.id for m in ctx.members.values() if m.can(model.PO_CREATE)] + [e for e in extra if e]


def receive(ctx: Ctx, data: dict) -> dict:
    need(ctx, model.RECEIPT_RECORD, "record receipts")
    conn = ctx.conn
    po_id, indent_id = clean(data.get("po_id")) or None, clean(data.get("indent_id")) or None
    if bool(po_id) == bool(indent_id):
        raise RuleError("Receive against either a purchase order or an indent")
    if po_id:
        po = get_or_404(conn, "pos", po_id, ctx.company_id, "Purchase order")
        if po["status"] not in ("issued", "partially_fulfilled"):
            raise RuleError("Nothing can be received on a purchase order that is %s" % po["status"].replace("_", " "))
        site_id = po["site_id"]
        indent_id = po["indent_id"]
    else:
        ind = indents.load(ctx, indent_id)
        if ind["status"] not in indents.LIVE_INDENT:
            raise RuleError("This indent is not open for receipt")
        site_id = ind["site_id"]
    if site_id not in ctx.me.site_ids:
        raise Forbidden("Only a storekeeper assigned to this site can record a receipt")

    remarks = clean(data.get("remarks"))
    photos = []
    for pid in ids_in(data.get("photo_ids"), "photos"):
        d = db.row(conn, "SELECT * FROM documents WHERE id=? AND company_id=? AND uploaded_by=?", (pid, ctx.company_id, ctx.id))
        if not d:
            raise RuleError("A photo could not be found: upload it again")
        photos.append(d["id"])
    if not photos and not remarks:
        raise RuleError("Attach a photo of the material or write remarks: one of the two is required")

    lines, flagged = [], False
    for ln in rows_in(data.get("lines"), "lines"):
        q = qty3(ln.get("quantity"), "Quantity received")
        if q == 0:
            continue
        if q < 0:
            raise RuleError("Quantity received cannot be negative")
        cond = ln.get("condition") or "good"
        if cond not in CONDITIONS:
            raise RuleError("Condition must be good, partially damaged, damaged or rejected")
        note = clean(ln.get("note"))
        if po_id:
            item = db.row(conn, "SELECT * FROM po_items WHERE id=? AND po_id=?", (ln.get("po_item_id"), po_id))
            if not item:
                raise RuleError("Unknown item on this purchase order")
            outstanding = num(item["quantity"]) - num(item["received"])
        else:
            item = db.row(conn, "SELECT * FROM indent_items WHERE id=? AND indent_id=?", (ln.get("item_id"), indent_id))
            if not item:
                raise RuleError("Unknown item on this indent")
            outstanding = num(item["dispatched"]) - num(item["dispatch_received"])
        if q > outstanding:
            raise RuleError("%s: only %s %s is outstanding" % (item["description"], format(outstanding.normalize(), "f"), item["unit"]))
        if cond != "good":
            flagged = True
            if not note:
                raise RuleError("%s: describe what is wrong with the %s material" % (item["description"], {"partially_damaged": "partly damaged"}.get(cond, cond)))
        lines.append((item, q, cond, note))
    if not lines:
        raise RuleError("Enter a quantity for at least one item")

    grn_id = db.new_id()
    number = next_number(conn, ctx.company_id, "GRN", site_id)
    conn.execute("INSERT INTO grns(id, company_id, number, po_id, indent_id, site_id, received_by, remarks, challan_no, received_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (grn_id, ctx.company_id, number, po_id, indent_id, site_id, ctx.id, remarks or None, clean(data.get("challan_no")) or None, now()))
    for item, q, cond, note in lines:
        conn.execute("INSERT INTO grn_items(id, grn_id, po_item_id, indent_item_id, description, unit, quantity, condition, note) VALUES (?,?,?,?,?,?,?,?,?)",
                     (db.new_id(), grn_id, item["id"] if po_id else None, (item["indent_item_id"] if po_id else item["id"]), item["description"], item["unit"], float(q), cond, note or None))
        accepted = float(q) if cond in ACCEPTED else 0.0
        if not accepted:
            continue
        if po_id:
            conn.execute("UPDATE po_items SET received=received+? WHERE id=?", (accepted, item["id"]))
            if item["indent_item_id"]:
                conn.execute("UPDATE indent_items SET received=received+? WHERE id=?", (accepted, item["indent_item_id"]))
        else:
            conn.execute("UPDATE indent_items SET received=received+?, dispatch_received=dispatch_received+? WHERE id=?", (accepted, accepted, item["id"]))
    for pid in photos:
        conn.execute("UPDATE documents SET entity_type='grn', entity_id=?, category='receipt_photo' WHERE id=?", (grn_id, pid))

    if po_id:
        its = db.rows(conn, "SELECT quantity, received FROM po_items WHERE po_id=?", (po_id,))
        got = any(num(i["received"]) > 0 for i in its)      # damaged or rejected material alone leaves the PO open as issued
        status = "fulfilled" if all(num(i["received"]) >= num(i["quantity"]) for i in its) else ("partially_fulfilled" if got else "issued")
        conn.execute("UPDATE pos SET status=?, updated_at=? WHERE id=?", (status, now(), po_id))
        log(conn, "po", po_id, ctx.id, "Received: GRN %s" % number, remarks)
    # A combined order brings material for several indents: each one that got something is updated and told.
    got_for = [r["indent_id"] for r in db.rows(conn, "SELECT DISTINCT ii.indent_id FROM grn_items gi JOIN indent_items ii ON ii.id=gi.indent_item_id WHERE gi.grn_id=?", (grn_id,))]
    served = sorted(set(got_for) | ({indent_id} if indent_id else set()), key=lambda x: x != indent_id)
    for iid in served:
        log(conn, "indent", iid, ctx.id, "Material received: GRN %s" % number, remarks)
        indents.check_complete(conn, iid, ctx.id, ctx.company_id)
    ind_row = db.row(conn, "SELECT * FROM indents WHERE id=?", (indent_id,)) if indent_id else None
    who = _procurement(ctx, [po["created_by"]] if po_id else [ind_row["assigned_to"]] if ind_row else [])
    what = ", ".join("%s %s %s%s" % (format(q.normalize(), "f"), it["unit"], it["description"], "" if c == "good" else " (%s)" % c.replace("_", " ")) for it, q, c, _ in lines)
    if flagged:
        top = [m.id for m in ctx.members.values() if m.active and m.po_limit is None and m.can(model.PO_APPROVE)]   # the MD
        notify(conn, list(who) + top, "GRN %s has damaged or rejected material: %s. Please follow up with the vendor." % (number, what), "#/receipts/" + grn_id, skip=ctx.id)
    else:
        notify(conn, who if po_id else [], "GRN %s recorded at site: %s" % (number, what), "#/receipts/" + grn_id, skip=ctx.id)
    for iid in served:
        r = db.row(conn, "SELECT * FROM indents WHERE id=?", (iid,))
        notify(conn, [r["created_by"]] + json_list(r["involved"]), "Material received on your indent %s (GRN %s): %s" % (r["number"], number, what), "#/receipts/" + grn_id, skip=ctx.id)
    emit(ctx, "grn.recorded", "grn", grn_id, ctx.id, ctx.company_id, number=number, flagged=flagged)
    return db.row(conn, "SELECT * FROM grns WHERE id=?", (grn_id,))


def reverse(ctx: Ctx, grn_id: str, remarks: str) -> dict:
    """Undo a receipt entered by mistake: the quantities go back to outstanding. The procurement manager does it,
    with a reason; the storekeeper who recorded it and procurement are told."""
    need(ctx, model.PO_CLOSE, "reverse a receipt (the procurement manager does this)")
    conn = ctx.conn
    g = get_or_404(conn, "grns", grn_id, ctx.company_id, "Receipt")
    if g["reversed_at"]:
        raise RuleError("This receipt has already been reversed")
    if not clean(remarks):
        raise RuleError("Say why the receipt is being reversed")
    if g["po_id"]:
        po = db.row(conn, "SELECT * FROM pos WHERE id=?", (g["po_id"],))
        if po["status"] in ("closed", "cancelled"):
            raise RuleError("The purchase order is %s, so a receipt on it can no longer be reversed" % po["status"])
    for gi in db.rows(conn, "SELECT * FROM grn_items WHERE grn_id=?", (grn_id,)):
        if gi["condition"] not in ACCEPTED:
            continue
        q = float(gi["quantity"])
        if gi["po_item_id"]:
            conn.execute("UPDATE po_items SET received=MAX(received-?,0) WHERE id=?" if not db.USE_PG else "UPDATE po_items SET received=GREATEST(received-?,0) WHERE id=?", (q, gi["po_item_id"]))
            if gi["indent_item_id"]:
                conn.execute("UPDATE indent_items SET received=received-? WHERE id=?", (q, gi["indent_item_id"]))
        elif gi["indent_item_id"]:
            conn.execute("UPDATE indent_items SET received=received-?, dispatch_received=dispatch_received-? WHERE id=?", (q, q, gi["indent_item_id"]))
    conn.execute("UPDATE grns SET reversed_at=?, reversed_by=?, reverse_reason=? WHERE id=?", (now(), ctx.id, clean(remarks), grn_id))
    if g["po_id"]:
        its = db.rows(conn, "SELECT quantity, received FROM po_items WHERE po_id=?", (g["po_id"],))
        got = any(num(i["received"]) > 0 for i in its)
        status = "fulfilled" if all(num(i["received"]) >= num(i["quantity"]) for i in its) else ("partially_fulfilled" if got else "issued")
        conn.execute("UPDATE pos SET status=?, updated_at=? WHERE id=?", (status, now(), g["po_id"]))
        log(conn, "po", g["po_id"], ctx.id, "Receipt %s reversed" % g["number"], clean(remarks))
    served = {r["indent_id"] for r in db.rows(conn, "SELECT DISTINCT ii.indent_id FROM grn_items gi JOIN indent_items ii ON ii.id=gi.indent_item_id WHERE gi.grn_id=?", (grn_id,))}
    for iid in served | ({g["indent_id"]} if g["indent_id"] else set()):
        ind = db.row(conn, "SELECT * FROM indents WHERE id=?", (iid,))
        if ind["status"] == "completed":
            conn.execute("UPDATE indents SET status='in_procurement', completed_at=NULL, updated_at=? WHERE id=?", (now(), ind["id"]))
        log(conn, "indent", iid, ctx.id, "Receipt %s reversed" % g["number"], clean(remarks))
    notify(conn, [g["received_by"]] + _procurement(ctx), "GRN %s was reversed by %s: %s" % (g["number"], ctx.me.name, clean(remarks)), "#/receipts/" + grn_id, skip=ctx.id)
    emit(ctx, "grn.reversed", "grn", grn_id, ctx.id, ctx.company_id, number=g["number"])
    return db.row(conn, "SELECT * FROM grns WHERE id=?", (grn_id,))


# --------------------------------------------------------------------------- local purchases
def record_local(ctx: Ctx, data: dict) -> dict:
    conn = ctx.conn
    if not (ctx.me.can(model.RECEIPT_RECORD) or ctx.me.can(model.PO_CLOSE)):
        raise Forbidden("Only a storekeeper or the procurement manager records local purchases")
    site_id = req(data.get("site_id"), "Site")
    get_or_404(conn, "sites", site_id, ctx.company_id, "Site")
    if not ctx.me.can(model.PO_CLOSE) and site_id not in ctx.me.site_ids:
        raise Forbidden("You are not assigned to this site")
    vendor, bill_no = req(data.get("vendor_name"), "Shop or vendor name"), req(data.get("bill_no"), "Bill number")
    where = bills.same_bill(conn, ctx.company_id, vendor, bill_no)
    if where and where.startswith("indent"):
        raise RuleError("Bill %s from %s is already recorded on %s" % (bill_no, vendor, where))
    bill_date = parse_date(data.get("bill_date"), "Bill date")
    if bill_date > today():
        raise RuleError("The bill date cannot be in the future")
    its = []
    for n, it in enumerate(rows_in(data.get("items")), 1):
        desc = text(it.get("description"), "An item description", 300)
        q, amt = qty3(it.get("quantity"), "Item %d: quantity" % n), money2(it.get("amount"), "Item %d: amount" % n)
        if not desc and q == 0 and amt == 0:
            continue
        if not desc or not clean(it.get("unit")):
            raise RuleError("Item %d: description and unit are required" % n)
        if q <= 0 or amt <= 0:
            raise RuleError("Item %d: quantity and amount must be more than zero" % n)
        its.append((desc, clean(it.get("unit")), float(q), float(amt)))
    if not its and clean(data.get("bill_total")):
        # Only the bill's total was typed from the invoice: record it as one line.
        amt = money2(data.get("bill_total"), "Bill total")
        if amt <= 0:
            raise RuleError("The bill total must be more than zero")
        its.append(("As per bill", "lot", 1.0, float(amt)))
    if not its:
        raise RuleError("Add the items from the bill, or type the bill total")
    total = sum((Decimal(str(i[3])) for i in its), Decimal(0))
    limit = num(setting(conn, ctx.company_id, "local_purchase_limit", "10000"))
    if total > limit:
        raise RuleError("A local purchase is limited to Rs. %s. This bill is Rs. %s: raise an indent instead." % (inr(limit), inr(total)))
    docs = [db.row(conn, "SELECT * FROM documents WHERE id=? AND company_id=? AND uploaded_by=?", (d, ctx.company_id, ctx.id)) for d in ids_in(data.get("document_ids"), "files")]
    if not docs or not all(docs):
        raise RuleError("Attach the bill (a photo or PDF)")
    approver = _lp_approver(ctx, site_id)
    lp_id, number = db.new_id(), next_lp_number(conn, ctx.company_id, site_id)
    conn.execute("INSERT INTO local_purchases(id, company_id, number, site_id, recorded_by, vendor_name, bill_no, bill_date, total, reason, waiting_on) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (lp_id, ctx.company_id, number, site_id, ctx.id, vendor, bill_no, bill_date.isoformat(), float(total), clean(data.get("reason")) or None, approver.id))
    for desc, unit, q, amt in its:
        conn.execute("INSERT INTO local_purchase_items(id, lp_id, description, unit, quantity, amount) VALUES (?,?,?,?,?,?)", (db.new_id(), lp_id, desc, unit, q, amt))
    for d in docs:
        conn.execute("UPDATE documents SET entity_type='lp', entity_id=?, category='bill' WHERE id=?", (lp_id, d["id"]))
    log(conn, "lp", lp_id, ctx.id, "Recorded, waiting on %s" % approver.name)
    notify(conn, [approver.id], "Local purchase %s (Rs. %s) needs your approval" % (number, inr(total)), "#/local/" + lp_id)
    emit(ctx, "lp.recorded", "lp", lp_id, ctx.id, ctx.company_id, number=number, total=float(total))
    return db.row(conn, "SELECT * FROM local_purchases WHERE id=?", (lp_id,))


def _lp_approver(ctx: Ctx, site_id: str):
    """The site's project manager; otherwise the nearest manager above the person recording it."""
    pms = [m for m in ctx.members.values() if m.can(model.INDENT_APPROVE) and site_id in m.site_ids and m.id != ctx.id and m.active]
    if pms:
        return pms[0]
    return approvals.indent_approver(ctx.id, ctx.members)


def take_over_local(ctx: Ctx, lp_id: str, remarks: str) -> dict:
    """Anyone above the approver may take a waiting local purchase over, as for indents and orders."""
    conn = ctx.conn
    lp = get_or_404(conn, "local_purchases", lp_id, ctx.company_id, "Local purchase")
    if lp["status"] != "pending_approval" or not lp["waiting_on"]:
        raise RuleError("This local purchase is not waiting on anyone")
    if not ctx.me.can(model.INDENT_APPROVE) or lp["recorded_by"] == ctx.id:
        raise Forbidden("You cannot take this over")
    if not is_above(ctx.id, lp["waiting_on"], ctx.members):
        raise Forbidden("You can only take over work waiting on someone who reports to you")
    if not clean(remarks):
        raise RuleError("Say why you are taking this over")
    prev = ctx.members[lp["waiting_on"]].name
    tell = json_list(lp.get("escalated_by")) + [lp["waiting_on"]]
    conn.execute("UPDATE local_purchases SET waiting_on=?, escalated_by=? WHERE id=?", (ctx.id, json.dumps(tell), lp_id))
    log(conn, "lp", lp_id, ctx.id, "Taken over from %s" % prev, clean(remarks))
    notify(conn, [lp["waiting_on"], lp["recorded_by"]], "%s took over local purchase %s from %s: %s" % (ctx.me.name, lp["number"], prev, clean(remarks)), "#/local/" + lp_id, skip=ctx.id)
    return db.row(conn, "SELECT * FROM local_purchases WHERE id=?", (lp_id,))


def decide_local(ctx: Ctx, lp_id: str, approve: bool, remarks: str) -> dict:
    conn = ctx.conn
    lp = get_or_404(conn, "local_purchases", lp_id, ctx.company_id, "Local purchase")
    if lp["status"] != "pending_approval":
        raise RuleError("This local purchase has already been decided")
    if lp["waiting_on"] != ctx.id or not ctx.me.can(model.INDENT_APPROVE):
        raise Forbidden("This local purchase is not waiting for you")
    if lp["recorded_by"] == ctx.id:
        raise Forbidden("You recorded this yourself: someone else has to approve it")
    if not clean(remarks):
        raise RuleError("Remarks are required")
    status = "approved" if approve else "rejected"
    conn.execute("UPDATE local_purchases SET status=?, decided_by=?, decision_remarks=?, decided_at=?, waiting_on=NULL WHERE id=?",
                 (status, ctx.id, clean(remarks), now(), lp_id))
    log(conn, "lp", lp_id, ctx.id, status.capitalize(), clean(remarks))
    notify(conn, [lp["recorded_by"]] + json_list(lp.get("escalated_by")), "Local purchase %s was %s by %s: %s" % (lp["number"], status, ctx.me.name, clean(remarks)), "#/local/" + lp_id, skip=ctx.id)
    if approve:
        top = [m.id for m in ctx.members.values() if m.po_limit is None and m.can(model.PO_APPROVE)]
        notify(conn, top, "Local purchase %s (Rs. %s) approved by %s" % (lp["number"], inr(lp["total"]), ctx.me.name), "#/local/" + lp_id, skip=ctx.id)
    emit(ctx, "lp." + status, "lp", lp_id, ctx.id, ctx.company_id, number=lp["number"])
    return db.row(conn, "SELECT * FROM local_purchases WHERE id=?", (lp_id,))
