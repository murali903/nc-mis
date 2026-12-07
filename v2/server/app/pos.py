"""Purchase order use-cases."""
from __future__ import annotations

import json
from decimal import Decimal

from . import db, indents
from .core import (inr, Ctx, Forbidden, add_involved, clean, emit, get_or_404, json_list, log, need, next_number,
                   notify, now, num, req)
from .domain import approvals, model
from .domain.hierarchy import chain_above, is_above
from .domain.model import RuleError

LIVE = ("draft", "pending_approval", "approved", "issued", "partially_fulfilled", "fulfilled")


def load(ctx: Ctx, po_id: str) -> dict:
    return get_or_404(ctx.conn, "pos", po_id, ctx.company_id, "Purchase order")


def items(conn, po_id: str) -> list[dict]:
    return db.rows(conn, "SELECT * FROM po_items WHERE po_id=? ORDER BY line_no", (po_id,))


def line_total(it: dict) -> Decimal:
    return num(it["quantity"]) * num(it["rate"]) * (1 + num(it["gst_pct"]) / 100)


def total_of(its: list[dict]) -> Decimal:
    return sum((line_total(i) for i in its), Decimal(0)).quantize(Decimal("0.01"))


def value_for_limit(conn, po: dict) -> Decimal:
    """All live POs on the same indent added together, so splitting a purchase cannot dodge a limit."""
    if not po["indent_id"]:
        return num(po["total"])
    r = conn.execute("SELECT COALESCE(SUM(total),0) FROM pos WHERE indent_id=? AND status NOT IN ('cancelled','closed')",
                     (po["indent_id"],)).fetchone()[0]
    return num(r)


def _terms(raw) -> str:
    keep = ("payment", "delivery", "freight", "warranty", "inspection", "notes")
    d = raw if isinstance(raw, dict) else {}
    return json.dumps({k: clean(d.get(k)) for k in keep if clean(d.get(k))})


def save_draft(ctx: Ctx, data: dict, po_id: str | None = None) -> dict:
    need(ctx, model.PO_CREATE, "raise purchase orders")
    conn = ctx.conn
    if po_id:
        po = load(ctx, po_id)
        if po["status"] != "draft":
            raise RuleError("Only a draft purchase order can be edited")
        if po["created_by"] != ctx.id and not ctx.me.can(model.PO_CLOSE):
            raise Forbidden("Only the person who raised this PO (or the procurement manager) can edit it")
        indent_id = po["indent_id"]
    else:
        indent_id = clean(data.get("indent_id")) or None
        po = None
    if indent_id:
        ind = indents.load(ctx, indent_id)
        if ind["status"] not in indents.LIVE_INDENT:
            raise RuleError("A purchase order can be raised only on an approved indent")
        site_id = ind["site_id"]
    else:
        site_id = req(data.get("site_id"), "Site")
        get_or_404(conn, "sites", site_id, ctx.company_id, "Site")
    site = db.row(conn, "SELECT * FROM sites WHERE id=?", (site_id,))
    vendor_id = clean(data.get("vendor_id")) or None
    if vendor_id:
        v = db.row(conn, "SELECT * FROM vendors WHERE id=? AND company_id=?", (vendor_id, ctx.company_id))
        if not v or not v["active"]:
            raise RuleError("Choose an active vendor")
    lines = []
    for n, it in enumerate(data.get("items") or [], 1):
        desc, unit = clean(it.get("description")), clean(it.get("unit"))
        q, rate = num(it.get("quantity")), num(it.get("rate"))
        if not desc and q == 0:
            continue
        if q < 0 or rate < 0 or num(it.get("gst_pct")) < 0:
            raise RuleError("Item %d: quantity, rate and GST cannot be negative" % n)
        ii = clean(it.get("indent_item_id")) or None
        over = clean(it.get("over_reason")) or None
        if ii:
            if not indent_id:
                raise RuleError("Item %d is tied to an indent line but the PO has no indent" % n)
            item = db.row(conn, "SELECT * FROM indent_items WHERE id=? AND indent_id=?", (ii, indent_id))
            if not item:
                raise RuleError("Item %d does not belong to this indent" % n)
            room = indents.open_to_order(conn, item, exclude_po=po_id)
            if q > room and not over:
                raise RuleError("%s: only %s %s is left to order. Give a reason to order more." % (item["description"], format(room.normalize(), "f"), item["unit"]))
            desc, unit = desc or item["description"], unit or item["unit"]
        lines.append((ii, desc, unit, float(q), float(rate), float(num(it.get("gst_pct") if it.get("gst_pct") not in (None, "") else 18)), over))
    if po_id is None:
        po_id = db.new_id()
        conn.execute("INSERT INTO pos(id, company_id, indent_id, site_id, office_id, created_by) VALUES (?,?,?,?,?,?)",
                     (po_id, ctx.company_id, indent_id, site_id, site["office_id"], ctx.id))
        log(conn, "po", po_id, ctx.id, "Draft created")
    else:
        log(conn, "po", po_id, ctx.id, "Draft saved")
    conn.execute("DELETE FROM po_items WHERE po_id=?", (po_id,))
    for n, ln in enumerate(lines, 1):
        conn.execute("INSERT INTO po_items(id, po_id, indent_item_id, line_no, description, unit, quantity, rate, gst_pct, over_reason) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)", (db.new_id(), po_id, ln[0], n) + ln[1:])
    total = float(total_of(items(conn, po_id)))
    conn.execute("UPDATE pos SET vendor_id=?, delivery_date=?, remarks=?, terms=?, quotation_declaration=?, no_indent_reason=?, "
                 "total=?, site_id=?, updated_at=? WHERE id=?",
                 (vendor_id, clean(data.get("delivery_date")) or None, clean(data.get("remarks")) or None,
                  _terms(data.get("terms")), clean(data.get("quotation_declaration")) or None,
                  clean(data.get("no_indent_reason")) or None if not indent_id else None, total, site_id, now(), po_id))
    return load(ctx, po_id)


def _quotation_count(conn, po_id: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM documents WHERE entity_type='po' AND entity_id=? AND category='quotation'", (po_id,)).fetchone()[0]


def check_ready(conn, po: dict) -> list[dict]:
    its = items(conn, po["id"])
    if not its:
        raise RuleError("Add at least one item")
    if not po["indent_id"]:
        if not clean(po["no_indent_reason"]):
            raise RuleError("A purchase order without an indent needs a reason")
    if not po["vendor_id"]:
        raise RuleError("Choose a vendor")
    if not clean(po["delivery_date"]):
        raise RuleError("Delivery date is required")
    if not clean(po["remarks"]):
        raise RuleError("Remarks are required")
    for n, it in enumerate(its, 1):
        if num(it["quantity"]) <= 0:
            raise RuleError("Item %d: quantity must be more than zero" % n)
        if num(it["rate"]) <= 0:
            raise RuleError("Item %d: rate must be more than zero" % n)
        if not clean(it["description"]) or not clean(it["unit"]):
            raise RuleError("Item %d: description and unit are required" % n)
        if it["indent_item_id"]:
            item = db.row(conn, "SELECT * FROM indent_items WHERE id=?", (it["indent_item_id"],))
            if num(it["quantity"]) > indents.open_to_order(conn, item, exclude_po=po["id"]) and not clean(it["over_reason"]):
                raise RuleError("Item %d orders more than the indent asked for: give a reason" % n)
    if not _quotation_count(conn, po["id"]) and not clean(po["quotation_declaration"]):
        raise RuleError("Attach a quotation (PDF or image), or write why there is none")
    return its


def _refresh_total(conn, po_id: str) -> dict:
    total = float(total_of(items(conn, po_id)))
    conn.execute("UPDATE pos SET total=? WHERE id=?", (total, po_id))
    return db.row(conn, "SELECT * FROM pos WHERE id=?", (po_id,))


def _number(ctx: Ctx, po: dict) -> str:
    return po["number"] or next_number(ctx.conn, ctx.company_id, "PO", po["office_id"])


def _own(ctx: Ctx, po: dict) -> None:
    if po["created_by"] != ctx.id and not ctx.me.can(model.PO_CLOSE):
        raise Forbidden("Only the person who raised this PO (or the procurement manager) can do this")


def submit(ctx: Ctx, po_id: str) -> dict:
    """Send up for approval. Goes to the nearest person above whose limit covers it."""
    need(ctx, model.PO_CREATE, "raise purchase orders")
    conn = ctx.conn
    po = load(ctx, po_id)
    if po["status"] != "draft":
        raise RuleError("Only a draft can be sent for approval")
    _own(ctx, po)
    check_ready(conn, po)
    po = _refresh_total(conn, po_id)
    value = value_for_limit(conn, po)
    route = approvals.po_route(ctx.id, value, ctx.members)
    if route.approver is None:
        raise RuleError("This purchase order is within your own limit: issue it directly")
    number = _number(ctx, po)
    conn.execute("UPDATE pos SET status='pending_approval', number=?, waiting_on=?, escalated_by='[]', last_remarks=NULL, updated_at=? WHERE id=?",
                 (number, route.approver.id, now(), po_id))
    skipped = ", passing over " + ", ".join(m.name for m in route.skipped) + " (above their limit)" if route.skipped else ""
    log(conn, "po", po_id, ctx.id, "Sent for approval to %s" % route.approver.name, "Value for limit Rs. %s%s" % (inr(value), skipped))
    notify(conn, [route.approver.id], "PO %s (Rs. %s) is waiting for your approval" % (number, inr(po["total"])), "#/pos/" + po_id)
    emit(ctx, "po.submitted", "po", po_id, ctx.id, ctx.company_id, number=number, approver=route.approver.id)
    return load(ctx, po_id)


def _prelude(ctx: Ctx, po_id: str, remarks: str, what: str) -> tuple[dict, Decimal]:
    po = load(ctx, po_id)
    if po["status"] != "pending_approval":
        raise RuleError("This purchase order is not waiting for approval")
    value = value_for_limit(ctx.conn, po)
    approvals.can_decide_po(ctx.id, po["created_by"], value, po["waiting_on"], ctx.members)
    if not clean(remarks):
        raise RuleError("Remarks are required to %s a purchase order" % what)
    return po, value


def approve(ctx: Ctx, po_id: str, remarks: str) -> dict:
    po, _ = _prelude(ctx, po_id, remarks, "approve")
    ctx.conn.execute("UPDATE pos SET status='approved', waiting_on=NULL, last_remarks=?, updated_at=? WHERE id=?", (clean(remarks), now(), po_id))
    add_involved(ctx.conn, "pos", po_id, ctx.id)
    log(ctx.conn, "po", po_id, ctx.id, "Approved", clean(remarks))
    notify(ctx.conn, [po["created_by"]] + json_list(po["escalated_by"]), "PO %s was approved by %s: you can issue it" % (po["number"], ctx.me.name),
           "#/pos/" + po_id, skip=ctx.id)
    emit(ctx, "po.approved", "po", po_id, ctx.id, ctx.company_id, number=po["number"])
    return load(ctx, po_id)


def reject(ctx: Ctx, po_id: str, remarks: str) -> dict:
    po, _ = _prelude(ctx, po_id, remarks, "reject")
    ctx.conn.execute("UPDATE pos SET status='draft', waiting_on=NULL, last_remarks=?, updated_at=? WHERE id=?", (clean(remarks), now(), po_id))
    add_involved(ctx.conn, "pos", po_id, ctx.id)
    log(ctx.conn, "po", po_id, ctx.id, "Rejected: returned to draft", clean(remarks))
    notify(ctx.conn, [po["created_by"]] + json_list(po["escalated_by"]), "PO %s was rejected by %s" % (po["number"], ctx.me.name), "#/pos/" + po_id, skip=ctx.id)
    emit(ctx, "po.rejected", "po", po_id, ctx.id, ctx.company_id, number=po["number"])
    return load(ctx, po_id)


def escalate(ctx: Ctx, po_id: str, remarks: str) -> dict:
    po = load(ctx, po_id)
    if po["status"] != "pending_approval" or po["waiting_on"] != ctx.id:
        raise RuleError("This purchase order is not waiting for you")
    if not clean(remarks):
        raise RuleError("Remarks are required to escalate")
    value = value_for_limit(ctx.conn, po)
    target = None
    for boss in chain_above(ctx.id, ctx.members):
        if boss.can(model.PO_APPROVE) and boss.covers(value):
            target = boss
            break
    if not target:
        raise RuleError("There is nobody above you who can approve a purchase order of this value")
    esc = json_list(po["escalated_by"]) + [ctx.id]
    ctx.conn.execute("UPDATE pos SET waiting_on=?, escalated_by=?, updated_at=? WHERE id=?", (target.id, json.dumps(esc), now(), po_id))
    add_involved(ctx.conn, "pos", po_id, ctx.id)
    log(ctx.conn, "po", po_id, ctx.id, "Escalated to %s" % target.name, clean(remarks))
    notify(ctx.conn, [target.id], "PO %s was escalated to you by %s" % (po["number"], ctx.me.name), "#/pos/" + po_id)
    return load(ctx, po_id)


def take_over(ctx: Ctx, po_id: str, remarks: str) -> dict:
    po = load(ctx, po_id)
    if po["status"] != "pending_approval" or not po["waiting_on"]:
        raise RuleError("This purchase order is not waiting on anyone")
    if not ctx.me.can(model.PO_APPROVE) or po["created_by"] == ctx.id:
        raise Forbidden("You cannot take this over")
    if not is_above(ctx.id, po["waiting_on"], ctx.members):
        raise Forbidden("You can only take over work waiting on someone who reports to you")
    if not ctx.me.covers(value_for_limit(ctx.conn, po)):
        raise RuleError("This purchase order is above your limit")
    if not clean(remarks):
        raise RuleError("Say why you are taking this over")
    prev = ctx.members[po["waiting_on"]].name
    ctx.conn.execute("UPDATE pos SET waiting_on=?, updated_at=? WHERE id=?", (ctx.id, now(), po_id))
    log(ctx.conn, "po", po_id, ctx.id, "Taken over from %s" % prev, clean(remarks))
    notify(ctx.conn, [po["waiting_on"]], "%s took over PO %s" % (ctx.me.name, po["number"]), "#/pos/" + po_id)
    return load(ctx, po_id)


def issue(ctx: Ctx, po_id: str) -> dict:
    need(ctx, model.PO_CREATE, "issue purchase orders")
    conn = ctx.conn
    po = load(ctx, po_id)
    direct = False
    if po["status"] == "approved":
        pass
    elif po["status"] == "draft":
        if not po["indent_id"]:
            raise RuleError("A purchase order without an indent always needs approval from above")
        if not ctx.me.can(model.PO_APPROVE):
            raise Forbidden("Your role cannot issue directly: send it for approval")
        _own(ctx, po)
        check_ready(conn, po)
        po = _refresh_total(conn, po_id)
        value = value_for_limit(conn, po)
        if not ctx.me.covers(value):
            raise RuleError("Rs. %s is above your limit of Rs. %s: send it for approval" % (inr(value), inr(ctx.me.po_limit)))
        direct = True
    else:
        raise RuleError("This purchase order cannot be issued from '%s'" % po["status"].replace("_", " "))
    number = _number(ctx, po)
    conn.execute("UPDATE pos SET status='issued', number=?, waiting_on=NULL, issued_at=?, updated_at=? WHERE id=?", (number, now(), now(), po_id))
    log(conn, "po", po_id, ctx.id, "Issued" + (" directly, within limit" if direct else ""))
    if po["indent_id"]:
        ind = db.row(conn, "SELECT * FROM indents WHERE id=?", (po["indent_id"],))
        indents.start_procurement(conn, ind, ctx.id)
        keepers = [m.id for m in ctx.members.values() if m.can(model.RECEIPT_RECORD) and po["site_id"] in m.site_ids]
        notify(conn, keepers + [ind["created_by"]], "PO %s is issued; delivery expected %s" % (number, po["delivery_date"]), "#/pos/" + po_id, skip=ctx.id)
    if direct:
        notify(conn, [m.id for m in chain_above(ctx.id, ctx.members) if m.can(model.PO_APPROVE)],
               "PO %s (Rs. %s) was issued directly by %s within their limit" % (number, inr(po["total"]), ctx.me.name), "#/pos/" + po_id)
    emit(ctx, "po.issued", "po", po_id, ctx.id, ctx.company_id, number=number, direct=direct)
    return load(ctx, po_id)


def received_anything(conn, po_id: str) -> bool:
    return conn.execute("SELECT COUNT(*) FROM grns WHERE po_id=?", (po_id,)).fetchone()[0] > 0


def amend(ctx: Ctx, po_id: str, remarks: str) -> dict:
    need(ctx, model.PO_CREATE, "amend purchase orders")
    po = load(ctx, po_id)
    if po["status"] != "issued" or received_anything(ctx.conn, po_id):
        raise RuleError("Only an issued purchase order with nothing received yet can be amended")
    if not clean(remarks):
        raise RuleError("Say why the purchase order is being amended")
    ctx.conn.execute("UPDATE pos SET status='draft', waiting_on=NULL, updated_at=? WHERE id=?", (now(), po_id))
    log(ctx.conn, "po", po_id, ctx.id, "Reopened for amendment", clean(remarks))
    return load(ctx, po_id)


def cancel(ctx: Ctx, po_id: str, remarks: str) -> dict:
    need(ctx, model.PO_CREATE, "cancel purchase orders")
    po = load(ctx, po_id)
    if po["status"] != "draft":
        raise RuleError("Only a draft purchase order can be cancelled")
    _own(ctx, po)
    ctx.conn.execute("UPDATE pos SET status='cancelled', updated_at=? WHERE id=?", (now(), po_id))
    log(ctx.conn, "po", po_id, ctx.id, "Cancelled", clean(remarks))
    return load(ctx, po_id)


def link_indent(ctx: Ctx, po_id: str, indent_id: str) -> dict:
    need(ctx, model.PO_CREATE, "link purchase orders")
    conn = ctx.conn
    po = load(ctx, po_id)
    if po["indent_id"]:
        raise RuleError("This purchase order already has an indent")
    if po["status"] in ("cancelled", "closed"):
        raise RuleError("This purchase order is %s" % po["status"])
    ind = indents.load(ctx, indent_id)
    if ind["status"] not in indents.LIVE_INDENT:
        raise RuleError("Link it to an approved indent")
    if ind["site_id"] != po["site_id"]:
        raise RuleError("The indent is for a different site")
    ind_items = indents.items(conn, indent_id)
    matched = 0
    for it in items(conn, po_id):
        for ii in ind_items:
            if ii["description"].strip().lower() == it["description"].strip().lower() and not db.row(conn, "SELECT 1 FROM po_items WHERE po_id=? AND indent_item_id=?", (po_id, ii["id"])):
                conn.execute("UPDATE po_items SET indent_item_id=? WHERE id=?", (ii["id"], it["id"]))
                matched += 1
                break
    conn.execute("UPDATE pos SET indent_id=?, updated_at=? WHERE id=?", (indent_id, now(), po_id))
    if po["status"] in ("issued", "partially_fulfilled", "fulfilled"):
        indents.start_procurement(conn, ind, ctx.id)
        for ii in conn.execute("SELECT pi.indent_item_id, pi.received FROM po_items pi WHERE pi.po_id=? AND pi.indent_item_id IS NOT NULL", (po_id,)).fetchall():
            conn.execute("UPDATE indent_items SET received=received+? WHERE id=?", (ii["received"], ii["indent_item_id"]))
        indents.check_complete(conn, indent_id, ctx.id, ctx.company_id)
    log(conn, "po", po_id, ctx.id, "Linked to indent %s" % ind["number"], "%d of the lines matched an indent item" % matched)
    log(conn, "indent", indent_id, ctx.id, "Purchase order %s linked" % (po["number"] or "(draft)"))
    return load(ctx, po_id)


def close(ctx: Ctx, po_id: str, remarks: str) -> dict:
    need(ctx, model.PO_CLOSE, "close purchase orders")
    conn = ctx.conn
    po = load(ctx, po_id)
    if po["status"] not in ("issued", "partially_fulfilled", "fulfilled"):
        raise RuleError("Only an issued purchase order can be closed")
    if not clean(remarks):
        raise RuleError("Remarks are required to close a purchase order")
    short = 0
    for it in items(conn, po_id):
        left = num(it["quantity"]) - num(it["received"])
        if left > 0 and it["indent_item_id"]:
            conn.execute("UPDATE indent_items SET closed_short=closed_short+? WHERE id=?", (float(left), it["indent_item_id"]))
            short += 1
    conn.execute("UPDATE pos SET status='closed', closed_at=?, last_remarks=?, updated_at=? WHERE id=?", (now(), clean(remarks), now(), po_id))
    log(conn, "po", po_id, ctx.id, "Closed" + (" short" if short else ""), clean(remarks))
    emit(ctx, "po.closed", "po", po_id, ctx.id, ctx.company_id, number=po["number"], short=bool(short))
    if po["indent_id"]:
        indents.check_complete(conn, po["indent_id"], ctx.id, ctx.company_id)
    return load(ctx, po_id)
