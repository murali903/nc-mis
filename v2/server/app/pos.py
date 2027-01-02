"""Purchase order use-cases."""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

from . import db, indents
from .core import (rows_in, text, inr, Ctx, Forbidden, add_involved, clean, emit, get_or_404, ids_in, json_list, log, money2, need, next_number,
                   notify, now, num, qty3, req, today)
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


COUNTS_FOR_LIMIT = ("pending_approval", "approved", "issued", "partially_fulfilled", "fulfilled", "closed")


def indent_ids(conn, po: dict) -> list:
    """Every indent this order serves, the main one first."""
    if not po["indent_id"]:
        return []
    more = db.rows(conn, "SELECT indent_id FROM po_indents WHERE po_id=? AND indent_id<>? ORDER BY indent_id", (po["id"], po["indent_id"]))
    return [po["indent_id"]] + [r["indent_id"] for r in more]


def value_for_limit(conn, po: dict) -> Decimal:
    """This PO plus the other POs on the same indent that are pending, approved or issued, so splitting a purchase
    cannot dodge a limit. Drafts (including one rejected back to draft) and cancelled POs do not count."""
    own = num(po["total"])
    if not po["indent_id"]:
        return own
    ids = indent_ids(conn, po)
    marks = ",".join("?" * len(ids))
    r = conn.execute("SELECT COALESCE(SUM(total),0) FROM pos WHERE (indent_id IN (%s) OR id IN (SELECT po_id FROM po_indents WHERE indent_id IN (%s))) "
                     "AND id<>? AND status IN (%s)" % (marks, marks, ",".join("?" * len(COUNTS_FOR_LIMIT))),
                     tuple(ids) * 2 + (po["id"],) + COUNTS_FOR_LIMIT).fetchone()[0]
    return own + num(r)


def _managers(ctx: Ctx) -> list:
    """The procurement managers (people who may close POs)."""
    return [m.id for m in ctx.members.values() if m.can(model.PO_CLOSE)]


def _site_people(ctx: Ctx, po: dict) -> list:
    """Storekeepers at the site and the indent's raiser and approvers: the people who expect the delivery."""
    out = [m.id for m in ctx.members.values() if m.can(model.RECEIPT_RECORD) and po["site_id"] in m.site_ids]
    for iid in indent_ids(ctx.conn, po):
        ind = db.row(ctx.conn, "SELECT created_by, involved FROM indents WHERE id=?", (iid,))
        if ind:
            out += [ind["created_by"]] + json_list(ind["involved"])
    return out


def _check_site_active(conn, site_id: str) -> None:
    s = db.row(conn, "SELECT name, active FROM sites WHERE id=?", (site_id,))
    if s and not s["active"]:
        raise RuleError("%s is not active: no new orders can be raised or issued for it" % s["name"])


def check_version(row: dict, data: dict, what: str) -> None:
    """Refuses a save made on a copy that someone else has changed since it was opened."""
    v = clean(str(data.get("version") or ""))
    if v and row.get("updated_at") and v != str(row["updated_at"]):
        raise RuleError("This %s was changed by someone else after you opened it. Reload the page and make your change again." % what)


def _describe_changes(old_items: list[dict], new_items: list[dict], old: dict, new: dict, vendor_name) -> list[str]:
    out = []
    if old.get("vendor_id") != new.get("vendor_id"):
        out.append("vendor changed to %s" % (vendor_name(new.get("vendor_id")) or "none"))
    if (old.get("delivery_date") or "") != (new.get("delivery_date") or ""):
        out.append("delivery date %s to %s" % (old.get("delivery_date") or "none", new.get("delivery_date") or "none"))
    before = {i["description"].strip().lower(): i for i in old_items}
    after = {i["description"].strip().lower(): i for i in new_items}
    for k, i in after.items():
        b = before.get(k)
        if not b:
            out.append("added %s" % i["description"])
            continue
        for f, label in (("quantity", "qty"), ("rate", "rate"), ("gst_pct", "GST")):
            if f in i and num(b.get(f)) != num(i.get(f)):
                out.append("%s %s %s to %s" % (i["description"], label, format(num(b.get(f)).normalize(), "f"), format(num(i.get(f)).normalize(), "f")))
    for k, b in before.items():
        if k not in after:
            out.append("removed %s" % b["description"])
    return out


def _terms(raw) -> str:
    keep = ("payment", "delivery", "freight", "warranty", "inspection", "notes")
    d = raw if isinstance(raw, dict) else {}
    return json.dumps({k: clean(d.get(k)) for k in keep if clean(d.get(k))})


def save_draft(ctx: Ctx, data: dict, po_id: str | None = None) -> dict:
    need(ctx, model.PO_CREATE, "raise purchase orders")
    conn = ctx.conn
    old_items = []
    if po_id:
        po = load(ctx, po_id)
        if po["status"] != "draft":
            raise RuleError("Only a draft purchase order can be edited")
        if po["created_by"] != ctx.id and not ctx.me.can(model.PO_CLOSE):
            raise Forbidden("Only the person who raised this PO (or the procurement manager) can edit it")
        check_version(po, data, "purchase order")
        old_items = items(conn, po_id)
        have = indent_ids(conn, po)
    else:
        po = None
        have = []
    asked = ids_in(data.get("indent_ids"), "indents") or (have if po else ids_in([data.get("indent_id")] if data.get("indent_id") else [], "indents"))
    chosen = list(dict.fromkeys(x for x in asked if x))
    if po and have and have[0] not in chosen:
        chosen.insert(0, have[0])
    if po and not have:
        chosen = []                                  # an order raised without an indent is linked with "Link to an indent"
    if len(chosen) > 10:
        raise RuleError("At most 10 indents on one purchase order")
    indent_id = chosen[0] if chosen else None
    numbers, site_id = {}, None
    for iid in chosen:
        ind = indents.load(ctx, iid)
        if ind["status"] not in indents.LIVE_INDENT and iid not in have:
            raise RuleError("A purchase order can be raised only on an approved indent")
        if iid not in have:
            indents.check_buyer(ctx, ind)
        if site_id and ind["site_id"] != site_id:
            raise RuleError("Indents on one purchase order must be for the same site")
        if indent_id == iid and ind["status"] not in indents.LIVE_INDENT and len(chosen) == 1:
            raise RuleError("A purchase order can be raised only on an approved indent")
        site_id, numbers[iid] = ind["site_id"], ind["number"]
    if not chosen:
        site_id = req(data.get("site_id"), "Site")
        get_or_404(conn, "sites", site_id, ctx.company_id, "Site")
    if not po_id:
        _check_site_active(conn, site_id)
    site = db.row(conn, "SELECT * FROM sites WHERE id=?", (site_id,))
    vendor_id = clean(data.get("vendor_id")) or None
    if vendor_id:
        v = db.row(conn, "SELECT * FROM vendors WHERE id=? AND company_id=?", (vendor_id, ctx.company_id))
        if not v or not v["active"]:
            raise RuleError("Choose an active vendor")
    lines, used = [], set()
    for n, it in enumerate(rows_in(data.get("items")), 1):
        desc, unit = text(it.get("description"), "An item description", 300), text(it.get("unit"), "A unit", 30)
        q, rate = qty3(it.get("quantity"), "Item %d: quantity" % n), money2(it.get("rate"), "Item %d: rate" % n)
        gst = num(it.get("gst_pct"), "Item %d: GST" % n) if it.get("gst_pct") not in (None, "") else Decimal(18)
        if not desc and q == 0:
            continue
        if gst > 28:
            raise RuleError("Item %d: GST above 28%% is not a GST rate" % n)
        if q < 0 or rate < 0 or gst < 0:
            raise RuleError("Item %d: quantity, rate and GST cannot be negative" % n)
        ii = clean(it.get("indent_item_id")) or None
        over = clean(it.get("over_reason")) or None
        if ii:
            if not indent_id:
                raise RuleError("Item %d is tied to an indent line but the PO has no indent" % n)
            item = db.row(conn, "SELECT * FROM indent_items WHERE id=?", (ii,))
            if not item or item["indent_id"] not in chosen:
                raise RuleError("Item %d does not belong to this indent" % n)
            room = indents.open_to_order(conn, item, exclude_po=po_id)
            if q > room and not over:
                raise RuleError("%s: only %s %s is left to order. Give a reason to order more." % (item["description"], format(room.normalize(), "f"), item["unit"]))
            desc, unit = desc or item["description"], unit or item["unit"]
            used.add(item["indent_id"])
        lines.append((ii, desc, unit, float(q), float(rate), float(gst), over))
    if po_id is None and not vendor_id and not lines:
        raise RuleError("Choose a vendor or add an item before saving")
    if len(chosen) > 1 and used:                      # an indent with nothing ticked is not part of the order
        chosen = [x for x in chosen if x in used]
        indent_id = chosen[0]
    if po_id is None:
        po_id = db.new_id()
        conn.execute("INSERT INTO pos(id, company_id, indent_id, site_id, office_id, created_by) VALUES (?,?,?,?,?,?)",
                     (po_id, ctx.company_id, indent_id, site_id, site["office_id"], ctx.id))
        log(conn, "po", po_id, ctx.id, "Draft created")
    elif po["issued_at"]:
        names = lambda vid: (db.row(conn, "SELECT name FROM vendors WHERE id=?", (vid,)) or {}).get("name") if vid else None
        new_items = [{"description": ln[1], "quantity": ln[3], "rate": ln[4], "gst_pct": ln[5]} for ln in lines]
        changes = _describe_changes(old_items, new_items, po, {"vendor_id": vendor_id, "delivery_date": clean(data.get("delivery_date")) or None}, names)
        log(conn, "po", po_id, ctx.id, "Amendment saved", ("Changes: " + "; ".join(changes)) if changes else "No change to vendor, dates or items")
    else:
        log(conn, "po", po_id, ctx.id, "Draft saved")
    # The office the PO is issued from decides the address and GSTIN printed on it. It starts as the site's office
    # and can be changed until the PO has a number (the number carries the office code).
    want = clean(data.get("office_id"))
    cur = db.row(conn, "SELECT number, office_id FROM pos WHERE id=?", (po_id,))
    if want and want != cur["office_id"]:
        if cur["number"]:
            raise RuleError("The issuing office cannot change once the PO has a number")
        o = db.row(conn, "SELECT active FROM offices WHERE id=? AND company_id=?", (want, ctx.company_id))
        if not o or not o["active"]:
            raise RuleError("Choose an active office to issue from")
        conn.execute("UPDATE pos SET office_id=? WHERE id=?", (want, po_id))
    conn.execute("DELETE FROM po_indents WHERE po_id=?", (po_id,))
    for iid in chosen[1:]:
        conn.execute("INSERT INTO po_indents(po_id, indent_id) VALUES (?,?)", (po_id, iid))
    conn.execute("DELETE FROM po_items WHERE po_id=?", (po_id,))
    for n, ln in enumerate(lines, 1):
        conn.execute("INSERT INTO po_items(id, po_id, indent_item_id, line_no, description, unit, quantity, rate, gst_pct, over_reason) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)", (db.new_id(), po_id, ln[0], n) + ln[1:])
    total = float(total_of(items(conn, po_id)))
    conn.execute("UPDATE pos SET vendor_id=?, delivery_date=?, remarks=?, terms=?, quotation_declaration=?, no_indent_reason=?, "
                 "total=?, site_id=?, indent_id=?, updated_at=? WHERE id=?",
                 (vendor_id, clean(data.get("delivery_date")) or None, clean(data.get("remarks")) or None,
                  _terms(data.get("terms")), clean(data.get("quotation_declaration")) or None,
                  clean(data.get("no_indent_reason")) or None if not indent_id else None, total, site_id, indent_id, now(), po_id))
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
    v = db.row(conn, "SELECT name, active FROM vendors WHERE id=?", (po["vendor_id"],))
    if not v or not v["active"]:
        raise RuleError("%s is no longer an active vendor: choose another" % (v["name"] if v else "The vendor"))
    if not clean(po["delivery_date"]):
        raise RuleError("Delivery date is required")
    try:
        due = dt.date.fromisoformat(clean(po["delivery_date"])[:10])
    except ValueError:
        raise RuleError("The delivery date is not a valid date")
    if due < today():
        raise RuleError("The delivery date %s is in the past" % due.strftime("%d %b %Y"))
    _check_site_active(conn, po["site_id"])
    o = db.row(conn, "SELECT name, active FROM offices WHERE id=?", (po["office_id"],))
    if not o or not o["active"]:
        raise RuleError("The %s office is not active: choose another office to issue from" % (o["name"] if o else "issuing"))
    if not clean(po["remarks"]):
        raise RuleError("Remarks are required")
    for n, it in enumerate(its, 1):
        if num(it["quantity"]) <= 0:
            raise RuleError("Item %d: quantity must be more than zero" % n)
        if num(it["rate"]) <= 0:
            raise RuleError("Item %d: rate must be more than zero" % n)
        if line_total(it).quantize(Decimal("0.01")) <= 0:
            raise RuleError("Item %d: the amount rounds to Rs. 0.00" % n)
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


def core_fdate(d) -> str:
    try:
        return dt.date.fromisoformat(str(d)[:10]).strftime("%d %b %Y").lstrip("0")
    except (TypeError, ValueError):
        return str(d or "")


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
    approver = route.approver
    back = _previous_approver(ctx, po, value)
    if back and (approver is None or back.id != approver.id and _ranks_above(ctx, back.id, approver.id)):
        approver = back                    # an amended PO goes back to whoever approved it before
    if approver is None:
        raise RuleError("This purchase order is within your own limit: issue it directly")
    number = _number(ctx, po)
    conn.execute("UPDATE pos SET status='pending_approval', number=?, waiting_on=?, escalated_by='[]', last_remarks=NULL, updated_at=? WHERE id=?",
                 (number, approver.id, now(), po_id))
    skipped = ", passing over " + ", ".join(m.name for m in route.skipped) + " (above their limit)" if route.skipped else ""
    amended = " (amended)" if po["issued_at"] else ""
    log(conn, "po", po_id, ctx.id, "Sent for approval to %s%s" % (approver.name, amended), "Value for limit Rs. %s%s" % (inr(value), skipped))
    notify(conn, [approver.id], "PO %s%s (Rs. %s) is waiting for your approval" % (number, amended, inr(po["total"])), "#/pos/" + po_id)
    notify(conn, [m.id for m in route.skipped], "PO %s (Rs. %s) went to %s because it is above your limit" % (number, inr(po["total"]), approver.name), "#/pos/" + po_id, skip=ctx.id)
    emit(ctx, "po.submitted", "po", po_id, ctx.id, ctx.company_id, number=number, approver=route.approver.id)
    return load(ctx, po_id)


def _previous_approver(ctx: Ctx, po: dict, value: Decimal):
    """For a PO amended after approval: the person who approved it, if they still can."""
    if not po["needs_reapproval"] or not po["approved_by"]:
        return None
    m = ctx.members.get(po["approved_by"])
    if m and m.id != ctx.id and m.can(model.PO_APPROVE) and m.covers(value):
        return m
    return None


def _ranks_above(ctx: Ctx, a: str, b: str) -> bool:
    return is_above(a, b, ctx.members) or a == b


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
    ctx.conn.execute("UPDATE pos SET status='approved', waiting_on=NULL, last_remarks=?, approved_by=?, needs_reapproval=0, updated_at=? WHERE id=?",
                     (clean(remarks), ctx.id, now(), po_id))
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
    notify(ctx.conn, [po["created_by"]] + json_list(po["escalated_by"]), "PO %s was rejected by %s: %s" % (po["number"], ctx.me.name, clean(remarks)), "#/pos/" + po_id, skip=ctx.id)
    emit(ctx, "po.rejected", "po", po_id, ctx.id, ctx.company_id, number=po["number"])
    return load(ctx, po_id)


def return_for_correction(ctx: Ctx, po_id: str, remarks: str) -> dict:
    """The approver sends the order back to its raiser to correct (rate, quantity, vendor, terms), then it comes up again."""
    po, _ = _prelude(ctx, po_id, remarks, "return")
    ctx.conn.execute("UPDATE pos SET status='draft', waiting_on=NULL, last_remarks=?, updated_at=? WHERE id=?", (clean(remarks), now(), po_id))
    add_involved(ctx.conn, "pos", po_id, ctx.id)
    log(ctx.conn, "po", po_id, ctx.id, "Returned for correction", clean(remarks))
    notify(ctx.conn, [po["created_by"]] + json_list(po["escalated_by"]), "PO %s was returned for correction by %s: %s" % (po["number"], ctx.me.name, clean(remarks)), "#/pos/" + po_id, skip=ctx.id)
    emit(ctx, "po.returned", "po", po_id, ctx.id, ctx.company_id, number=po["number"])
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
    tell = json_list(po["escalated_by"]) + ([po["waiting_on"]] if po["waiting_on"] not in json_list(po["escalated_by"]) else [])
    ctx.conn.execute("UPDATE pos SET waiting_on=?, escalated_by=?, updated_at=? WHERE id=?", (ctx.id, json.dumps(tell), now(), po_id))
    log(ctx.conn, "po", po_id, ctx.id, "Taken over from %s" % prev, clean(remarks))
    notify(ctx.conn, [po["waiting_on"], po["created_by"]], "%s took over PO %s from %s: %s" % (ctx.me.name, po["number"], prev, clean(remarks)), "#/pos/" + po_id, skip=ctx.id)
    return load(ctx, po_id)


def issue(ctx: Ctx, po_id: str) -> dict:
    need(ctx, model.PO_CREATE, "issue purchase orders")
    conn = ctx.conn
    po = load(ctx, po_id)
    direct = False
    if po["status"] == "approved":
        _own(ctx, po)
        check_ready(conn, po)
    elif po["status"] == "draft":
        if not po["indent_id"]:
            raise RuleError("A purchase order without an indent always needs approval from above")
        if po["needs_reapproval"]:
            raise RuleError("This purchase order was approved from above before it was amended: send it back for approval")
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
    amended = bool(po["issued_at"])
    log(conn, "po", po_id, ctx.id, ("Re-issued after amendment" if amended else "Issued") + (" directly, within limit" if direct else ""))
    when = core_fdate(po["delivery_date"])
    for iid in indent_ids(conn, po):
        indents.start_procurement(conn, db.row(conn, "SELECT * FROM indents WHERE id=?", (iid,)), ctx.id)
    notify(conn, _site_people(ctx, po), "PO %s %s; delivery expected %s" % (number, "was amended and re-issued" if amended else "is issued", when), "#/pos/" + po_id, skip=ctx.id)
    if po["created_by"] != ctx.id:
        notify(conn, [po["created_by"]], "%s issued your PO %s" % (ctx.me.name, number), "#/pos/" + po_id)
    if direct:
        notify(conn, [m.id for m in chain_above(ctx.id, ctx.members) if m.can(model.PO_APPROVE)],
               "PO %s (Rs. %s) was %s directly by %s within their limit" % (number, inr(po["total"]), "amended and re-issued" if amended else "issued", ctx.me.name), "#/pos/" + po_id)
    emit(ctx, "po.issued", "po", po_id, ctx.id, ctx.company_id, number=number, direct=direct)
    return load(ctx, po_id)


SEND_BY = {"whatsapp": "WhatsApp", "email": "email"}


def sent_to_vendor(ctx: Ctx, po_id: str, channel: str, to: str) -> dict:
    """Notes that the order was opened for sending. The message goes from the sender's own WhatsApp or email,
    so the application records where it was addressed, not that it arrived."""
    need(ctx, model.PO_CREATE, "send purchase orders")
    po = load(ctx, po_id)
    if po["status"] not in ("issued", "partially_fulfilled"):
        raise RuleError("Only an issued purchase order is sent to the vendor")
    if channel not in SEND_BY:
        raise RuleError("Choose WhatsApp or email")
    to = text(to, "The number or email", 200)
    if channel == "email":
        if "@" not in to or " " in to:
            raise RuleError("Enter the vendor's email address")
    else:
        to = "".join(c for c in to if c.isdigit())
        if not 10 <= len(to) <= 15:
            raise RuleError("Enter a mobile number of at least 10 digits")
    log(ctx.conn, "po", po_id, ctx.id, "Opened %s to send to the vendor" % SEND_BY[channel], "To " + to)
    return po


def received_anything(conn, po_id: str) -> bool:
    return conn.execute("SELECT COUNT(*) FROM grns WHERE po_id=? AND reversed_at IS NULL", (po_id,)).fetchone()[0] > 0


def can_amend(ctx: Ctx, po: dict) -> bool:
    """The procurement manager, or the person who raised it (the manager is told)."""
    return ctx.me.can(model.PO_CREATE) and (po["created_by"] == ctx.id or ctx.me.can(model.PO_CLOSE))


def amend(ctx: Ctx, po_id: str, remarks: str) -> dict:
    need(ctx, model.PO_CREATE, "amend purchase orders")
    po = load(ctx, po_id)
    if po["status"] != "issued" or received_anything(ctx.conn, po_id):
        raise RuleError("Only an issued purchase order with nothing received yet can be amended")
    if not can_amend(ctx, po):
        raise Forbidden("Only the procurement manager or the person who raised this PO can amend it")
    if not clean(remarks):
        raise RuleError("Say why the purchase order is being amended")
    reapprove = 1 if po["approved_by"] else 0
    ctx.conn.execute("UPDATE pos SET status='draft', waiting_on=NULL, needs_reapproval=?, amend_count=amend_count+1, updated_at=? WHERE id=?", (reapprove, now(), po_id))
    log(ctx.conn, "po", po_id, ctx.id, "Reopened for amendment", clean(remarks))
    message = "PO %s was taken back for amendment by %s: %s. Hold the delivery until it is re-issued." % (po["number"], ctx.me.name, clean(remarks))
    notify(ctx.conn, _site_people(ctx, po) + _managers(ctx) + [po["created_by"], po["approved_by"]], message, "#/pos/" + po_id, skip=ctx.id)
    return load(ctx, po_id)


def cancel(ctx: Ctx, po_id: str, remarks: str) -> dict:
    need(ctx, model.PO_CREATE, "cancel purchase orders")
    po = load(ctx, po_id)
    if po["status"] not in ("draft", "approved"):
        raise RuleError("Only a draft or an approved (not yet issued) purchase order can be cancelled. An issued one is amended first, or closed.")
    _own(ctx, po)
    if po["issued_at"] and not ctx.me.can(model.PO_CLOSE):
        raise Forbidden("This purchase order was issued to the vendor: only the procurement manager can cancel it")
    if not clean(remarks):
        raise RuleError("Say why the purchase order is being cancelled")
    ctx.conn.execute("UPDATE pos SET status='cancelled', waiting_on=NULL, needs_reapproval=0, updated_at=? WHERE id=?", (now(), po_id))
    log(ctx.conn, "po", po_id, ctx.id, "Cancelled", clean(remarks))
    if po["number"]:
        people = [po["created_by"], po["approved_by"]] + json_list(po["involved"]) + _managers(ctx) + (_site_people(ctx, po) if po["issued_at"] else [])
        notify(ctx.conn, people, "PO %s was cancelled by %s: %s" % (po["number"], ctx.me.name, clean(remarks)), "#/pos/" + po_id, skip=ctx.id)
    emit(ctx, "po.cancelled", "po", po_id, ctx.id, ctx.company_id, number=po["number"])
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
    if not matched:
        raise RuleError("None of this order's items is on indent %s. Link it to the indent the material was asked for on." % ind["number"])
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
    for iid in indent_ids(conn, po):
        indents.check_complete(conn, iid, ctx.id, ctx.company_id)
    return load(ctx, po_id)
