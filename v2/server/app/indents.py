"""Indent use-cases: each function is one action, run inside one transaction by the
API layer. It loads, checks the rules (in domain/), saves, notifies and logs."""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

from . import db
from .core import (Ctx, Forbidden, NotFound, add_involved, clean, emit, get_or_404, json_list, log,
                   members_with, need, next_number, notify, now, num, parse_date, req, today)
from .domain import approvals, model
from .domain.hierarchy import is_above
from .domain.model import RuleError

EDITABLE = ("draft", "returned_for_revision", "rejected")
LIVE_INDENT = ("approved", "in_procurement")


def load(ctx: Ctx, indent_id: str) -> dict:
    return get_or_404(ctx.conn, "indents", indent_id, ctx.company_id, "Indent")


def items(conn, indent_id: str) -> list[dict]:
    return db.rows(conn, "SELECT * FROM indent_items WHERE indent_id=? ORDER BY line_no", (indent_id,))


def ordered_qty(conn, indent_item_id: str) -> Decimal:
    r = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN p.status='closed' THEN pi.received WHEN p.status='cancelled' THEN 0 ELSE pi.quantity END),0) "
        "FROM po_items pi JOIN pos p ON p.id=pi.po_id WHERE pi.indent_item_id=?", (indent_item_id,)).fetchone()[0]
    return num(r)


def open_to_order(conn, item: dict, exclude_po: str | None = None) -> Decimal:
    """What a buyer can still put on a PO: asked for, less ordered, sent without a PO, or closed short."""
    ordered = num(conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN p.status='closed' THEN pi.received WHEN p.status='cancelled' THEN 0 ELSE pi.quantity END),0) "
        "FROM po_items pi JOIN pos p ON p.id=pi.po_id WHERE pi.indent_item_id=? AND p.id<>?",
        (item["id"], exclude_po or "")).fetchone()[0])
    left = num(item["quantity"]) - ordered - num(item["dispatched"]) - num(item["closed_short"])
    return max(left, Decimal(0))


def _items_in(raw, strict: bool) -> list[dict]:
    out = []
    for it in raw or []:
        desc, unit = clean(it.get("description")), clean(it.get("unit"))
        q = num(it.get("quantity"))
        if not desc and not unit and q == 0:
            continue
        if strict:
            n = len(out) + 1
            if not desc:
                raise RuleError("Item %d: description is required" % n)
            if q <= 0:
                raise RuleError("Item %d: quantity must be more than zero" % n)
            if not unit:
                raise RuleError("Item %d: unit is required" % n)
        out.append({"description": desc, "unit": unit, "quantity": float(q), "remarks": clean(it.get("remarks")) or None})
    return out


def _write_items(conn, indent_id: str, its: list[dict]) -> None:
    conn.execute("DELETE FROM indent_items WHERE indent_id=?", (indent_id,))
    for n, it in enumerate(its, 1):
        conn.execute("INSERT INTO indent_items(id, indent_id, line_no, description, unit, quantity, remarks) VALUES (?,?,?,?,?,?,?)",
                     (db.new_id(), indent_id, n, it["description"], it["unit"], it["quantity"], it["remarks"]))


def _check_site(ctx: Ctx, site_id: str) -> dict:
    site = get_or_404(ctx.conn, "sites", site_id, ctx.company_id, "Site")
    if not site["active"]:
        raise RuleError("This site is not active")
    if site_id not in ctx.me.site_ids:
        raise Forbidden("You are not assigned to this site")
    return site


def save_draft(ctx: Ctx, data: dict, indent_id: str | None = None) -> dict:
    need(ctx, model.INDENT_CREATE, "raise indents")
    conn = ctx.conn
    its = _items_in(data.get("items"), strict=False)
    req_date = clean(data.get("required_date")) or None
    priority = data.get("priority") if data.get("priority") in ("low", "normal", "urgent") else "normal"
    if indent_id:
        ind = load(ctx, indent_id)
        if ind["created_by"] != ctx.id:
            raise Forbidden("Only the person who raised an indent can edit it")
        if ind["status"] not in EDITABLE:
            raise RuleError("This indent can no longer be edited (it is %s)" % ind["status"].replace("_", " "))
        if data.get("site_id") and data["site_id"] != ind["site_id"]:
            _check_site(ctx, data["site_id"])
            conn.execute("UPDATE indents SET site_id=? WHERE id=?", (data["site_id"], indent_id))
        conn.execute("UPDATE indents SET required_date=?, purpose=?, priority=?, updated_at=? WHERE id=?",
                     (req_date, clean(data.get("purpose")) or None, priority, now(), indent_id))
        log(conn, "indent", indent_id, ctx.id, "Draft saved")
    else:
        site_id = req(data.get("site_id"), "Site")
        _check_site(ctx, site_id)
        indent_id = db.new_id()
        conn.execute("INSERT INTO indents(id, company_id, site_id, created_by, required_date, purpose, priority) VALUES (?,?,?,?,?,?,?)",
                     (indent_id, ctx.company_id, site_id, ctx.id, req_date, clean(data.get("purpose")) or None, priority))
        log(conn, "indent", indent_id, ctx.id, "Draft created")
    _write_items(conn, indent_id, its)
    return load(ctx, indent_id)


def delete_draft(ctx: Ctx, indent_id: str) -> None:
    ind = load(ctx, indent_id)
    if ind["created_by"] != ctx.id or ind["status"] != "draft":
        raise RuleError("Only your own drafts can be deleted")
    ctx.conn.execute("DELETE FROM documents WHERE entity_type='indent' AND entity_id=?", (indent_id,))
    ctx.conn.execute("DELETE FROM timeline WHERE entity_type='indent' AND entity_id=?", (indent_id,))
    ctx.conn.execute("DELETE FROM indents WHERE id=?", (indent_id,))


def submit(ctx: Ctx, indent_id: str) -> dict:
    conn = ctx.conn
    ind = load(ctx, indent_id)
    if ind["created_by"] != ctx.id:
        raise Forbidden("Only the person who raised an indent can submit it")
    if ind["status"] not in EDITABLE:
        raise RuleError("This indent has already been submitted")
    its = _items_in([dict(i) for i in items(conn, indent_id)], strict=True)
    if not its:
        raise RuleError("Add at least one item before submitting")
    due = parse_date(ind["required_date"], "Required date")
    if due < today():
        raise RuleError("The required date cannot be in the past")
    approver = approvals.indent_approver(ctx.id, ctx.members)
    number = ind["number"] or next_number(conn, ctx.company_id, "IND", ind["site_id"])
    resub = ind["status"] != "draft"
    conn.execute("UPDATE indents SET status='pending_approval', number=?, waiting_on=?, submitted_at=?, escalated_by='[]', "
                 "last_remarks=NULL, updated_at=? WHERE id=?", (number, approver.id, now(), now(), indent_id))
    log(conn, "indent", indent_id, ctx.id, "Resubmitted for approval" if resub else "Submitted for approval",
        "Waiting on %s" % approver.name)
    notify(conn, [approver.id], "Indent %s is waiting for your decision" % number, "#/indents/" + indent_id)
    emit(ctx, "indent.submitted", "indent", indent_id, ctx.id, ctx.company_id, number=number, approver=approver.id)
    return load(ctx, indent_id)


def _decide_prelude(ctx: Ctx, indent_id: str, remarks: str, what: str) -> dict:
    ind = load(ctx, indent_id)
    if ind["status"] != "pending_approval":
        raise RuleError("This indent is not waiting for approval")
    approvals.can_decide_indent(ctx.id, ind["created_by"], ind["waiting_on"], ctx.members)
    if not clean(remarks):
        raise RuleError("Remarks are required to %s an indent" % what)
    return ind


def _tell_outcome(ctx: Ctx, ind: dict, verb: str, remarks: str) -> None:
    people = [ind["created_by"]] + json_list(ind["escalated_by"])
    notify(ctx.conn, people, "Indent %s was %s by %s" % (ind["number"], verb, ctx.me.name), "#/indents/" + ind["id"], skip=ctx.id)


def approve(ctx: Ctx, indent_id: str, remarks: str) -> dict:
    ind = _decide_prelude(ctx, indent_id, remarks, "approve")
    conn = ctx.conn
    conn.execute("UPDATE indents SET status='approved', waiting_on=NULL, decided_at=?, last_remarks=?, updated_at=? WHERE id=?",
                 (now(), clean(remarks), now(), indent_id))
    add_involved(conn, "indents", indent_id, ctx.id)
    log(conn, "indent", indent_id, ctx.id, "Approved", clean(remarks))
    _tell_outcome(ctx, ind, "approved", remarks)
    buyers = [m.id for m in ctx.members.values() if m.can(model.PO_CREATE)]
    notify(conn, buyers, "Indent %s is approved and ready for procurement" % ind["number"], "#/indents/" + indent_id, skip=ctx.id)
    emit(ctx, "indent.approved", "indent", indent_id, ctx.id, ctx.company_id, number=ind["number"])
    return load(ctx, indent_id)


def send_back(ctx: Ctx, indent_id: str, remarks: str, reject: bool) -> dict:
    ind = _decide_prelude(ctx, indent_id, remarks, "reject" if reject else "return")
    status, verb = ("rejected", "rejected") if reject else ("returned_for_revision", "returned for revision")
    ctx.conn.execute("UPDATE indents SET status=?, waiting_on=NULL, decided_at=?, last_remarks=?, updated_at=? WHERE id=?",
                     (status, now(), clean(remarks), now(), indent_id))
    add_involved(ctx.conn, "indents", indent_id, ctx.id)
    log(ctx.conn, "indent", indent_id, ctx.id, verb.capitalize(), clean(remarks))
    _tell_outcome(ctx, ind, verb, remarks)
    emit(ctx, "indent." + status, "indent", indent_id, ctx.id, ctx.company_id, number=ind["number"])
    return load(ctx, indent_id)


def escalate(ctx: Ctx, indent_id: str, remarks: str) -> dict:
    ind = load(ctx, indent_id)
    if ind["status"] in LIVE_INDENT:                       # procurement hands an approved indent up to the MD
        return _escalate_approved(ctx, ind, remarks)
    ind = _decide_prelude(ctx, indent_id, remarks, "escalate")
    target = approvals.escalation_target(ctx.id, model.INDENT_APPROVE, ctx.members)
    esc = json_list(ind["escalated_by"]) + [ctx.id]
    ctx.conn.execute("UPDATE indents SET waiting_on=?, escalated_by=?, last_remarks=?, updated_at=? WHERE id=?",
                     (target.id, json.dumps(esc), clean(remarks), now(), indent_id))
    add_involved(ctx.conn, "indents", indent_id, ctx.id)
    log(ctx.conn, "indent", indent_id, ctx.id, "Escalated to %s" % target.name, clean(remarks))
    notify(ctx.conn, [target.id], "Indent %s was escalated to you by %s" % (ind["number"], ctx.me.name), "#/indents/" + indent_id)
    emit(ctx, "indent.escalated", "indent", indent_id, ctx.id, ctx.company_id, to=target.id)
    return load(ctx, indent_id)


def can_escalate_approved(ctx: Ctx, ind: dict) -> bool:
    if ind["status"] not in LIVE_INDENT or not ctx.me.can(model.PO_CREATE):
        return False
    live = ctx.conn.execute("SELECT COUNT(*) FROM pos WHERE indent_id=? AND status NOT IN ('cancelled')", (ind["id"],)).fetchone()[0]
    moved = ctx.conn.execute("SELECT COALESCE(SUM(dispatched+received),0) FROM indent_items WHERE indent_id=?", (ind["id"],)).fetchone()[0]
    return live == 0 and moved == 0


def _escalate_approved(ctx: Ctx, ind: dict, remarks: str) -> dict:
    if not ctx.me.can(model.PO_CREATE):
        raise Forbidden("Only procurement can escalate an approved indent")
    if not clean(remarks):
        raise RuleError("Remarks are required to escalate an indent")
    if not can_escalate_approved(ctx, ind):
        raise RuleError("This indent already has an order or material against it, so it cannot be escalated")
    target = approvals.escalation_target(ctx.id, model.INDENT_APPROVE, ctx.members)
    esc = json_list(ind["escalated_by"]) + [ctx.id]
    ctx.conn.execute("UPDATE indents SET status='pending_approval', waiting_on=?, escalated_by=?, last_remarks=?, updated_at=? WHERE id=?",
                     (target.id, json.dumps(esc), clean(remarks), now(), ind["id"]))
    log(ctx.conn, "indent", ind["id"], ctx.id, "Escalated to %s" % target.name, clean(remarks))
    notify(ctx.conn, [target.id], "Indent %s was escalated to you by %s" % (ind["number"], ctx.me.name), "#/indents/" + ind["id"])
    return load(ctx, ind["id"])


def take_over(ctx: Ctx, indent_id: str, remarks: str) -> dict:
    """A manager acts on something waiting on a person below them; recorded as such."""
    ind = load(ctx, indent_id)
    if ind["status"] != "pending_approval" or not ind["waiting_on"]:
        raise RuleError("This indent is not waiting on anyone")
    if not ctx.me.can(model.INDENT_APPROVE) or ind["created_by"] == ctx.id:
        raise Forbidden("You cannot take this indent over")
    if not is_above(ctx.id, ind["waiting_on"], ctx.members):
        raise Forbidden("You can only take over work waiting on someone who reports to you")
    if not clean(remarks):
        raise RuleError("Say why you are taking this over")
    prev = ctx.members[ind["waiting_on"]].name
    ctx.conn.execute("UPDATE indents SET waiting_on=?, updated_at=? WHERE id=?", (ctx.id, now(), indent_id))
    log(ctx.conn, "indent", indent_id, ctx.id, "Taken over from %s" % prev, clean(remarks))
    notify(ctx.conn, [ind["waiting_on"]], "%s took over indent %s" % (ctx.me.name, ind["number"]), "#/indents/" + indent_id)
    return load(ctx, indent_id)


def assign(ctx: Ctx, indent_id: str, buyer_id: str | None) -> dict:
    """The procurement manager hands an approved indent to a buyer, or any buyer takes it."""
    need(ctx, model.PO_CREATE, "handle procurement")
    ind = load(ctx, indent_id)
    if ind["status"] not in LIVE_INDENT:
        raise RuleError("Only an approved indent can be assigned")
    buyer_id = buyer_id or ctx.id
    buyer = ctx.members.get(buyer_id)
    if not buyer or not buyer.can(model.PO_CREATE) or not buyer.active:
        raise RuleError("That person cannot handle procurement")
    if buyer_id != ctx.id and not ctx.me.can(model.PO_CLOSE):
        raise Forbidden("Only the procurement manager can assign an indent to someone else")
    ctx.conn.execute("UPDATE indents SET assigned_to=?, status='in_procurement', updated_at=? WHERE id=?", (buyer_id, now(), indent_id))
    log(ctx.conn, "indent", indent_id, ctx.id, "Assigned to %s" % buyer.name)
    notify(ctx.conn, [buyer_id], "Indent %s was assigned to you" % ind["number"], "#/indents/" + indent_id, skip=ctx.id)
    return load(ctx, indent_id)


def start_procurement(conn, ind: dict, actor_id: str) -> None:
    """Called when the first PO or dispatch happens on an approved indent."""
    if ind["status"] == "approved":
        conn.execute("UPDATE indents SET status='in_procurement', assigned_to=COALESCE(assigned_to, ?), updated_at=? WHERE id=?",
                     (actor_id, now(), ind["id"]))


def dispatch(ctx: Ctx, indent_id: str, lines: list[dict], remarks: str, source: str = "", expected_date: str = "") -> dict:
    """Material sent to site without a purchase order."""
    need(ctx, model.PO_CREATE, "dispatch material")
    conn = ctx.conn
    ind = load(ctx, indent_id)
    if ind["status"] not in LIVE_INDENT:
        raise RuleError("Only an approved indent can be dispatched against")
    if not clean(source):
        raise RuleError("Say where the material comes from (own stock, another site or a vendor)")
    if not clean(expected_date):
        raise RuleError("An expected date is required")
    try:
        dt.date.fromisoformat(clean(expected_date)[:10])
    except ValueError:
        raise RuleError("The expected date is not a valid date")
    if not clean(remarks):
        raise RuleError("Notes are required (what was sent)")
    moved = 0
    for ln in lines or []:
        q = num(ln.get("quantity"))
        if q == 0:
            continue
        item = db.row(conn, "SELECT * FROM indent_items WHERE id=? AND indent_id=?", (ln.get("item_id"), indent_id))
        if not item:
            raise RuleError("Unknown item on this indent")
        if q < 0:
            raise RuleError("Quantity cannot be negative")
        if q > open_to_order(conn, item):
            raise RuleError("%s: only %s %s can still be sent" % (item["description"], format(open_to_order(conn, item).normalize(), "f"), item["unit"]))
        conn.execute("UPDATE indent_items SET dispatched=dispatched+? WHERE id=?", (float(q), item["id"]))
        moved += 1
    if not moved:
        raise RuleError("Enter a quantity for at least one item")
    start_procurement(conn, ind, ctx.id)
    conn.execute("UPDATE indents SET dispatch_source=?, dispatch_expected=? WHERE id=?", (clean(source), clean(expected_date)[:10], indent_id))
    log(conn, "indent", indent_id, ctx.id, "Dispatched to site without a PO", "From %s, expected %s. %s" % (clean(source), clean(expected_date)[:10], clean(remarks)))
    keepers = [m.id for m in ctx.members.values() if m.can(model.RECEIPT_RECORD) and ind["site_id"] in m.site_ids]
    notify(conn, keepers + [ind["created_by"]], "Material for indent %s is on its way to site" % ind["number"], "#/indents/" + indent_id, skip=ctx.id)
    emit(ctx, "indent.dispatched", "indent", indent_id, ctx.id, ctx.company_id)
    return load(ctx, indent_id)


def close_short(ctx: Ctx, indent_id: str, remarks: str) -> dict:
    """The balance of every item will not be supplied."""
    need(ctx, model.PO_CLOSE, "close an indent short")
    ind = load(ctx, indent_id)
    if ind["status"] not in LIVE_INDENT:
        raise RuleError("Only an indent in procurement can be closed short")
    if not clean(remarks):
        raise RuleError("Remarks are required to close short")
    for it in items(ctx.conn, indent_id):
        left = num(it["quantity"]) - num(it["received"]) - num(it["closed_short"])
        ordered_open = ctx.conn.execute(
            "SELECT COUNT(*) FROM po_items pi JOIN pos p ON p.id=pi.po_id WHERE pi.indent_item_id=? AND p.status NOT IN ('closed','cancelled')", (it["id"],)).fetchone()[0]
        if ordered_open:
            raise RuleError("Close or cancel the open purchase orders first")
        if left > 0:
            ctx.conn.execute("UPDATE indent_items SET closed_short=closed_short+? WHERE id=?", (float(left), it["id"]))
    log(ctx.conn, "indent", indent_id, ctx.id, "Closed short", clean(remarks))
    check_complete(ctx.conn, indent_id, ctx.id, ctx.company_id)
    return load(ctx, indent_id)


def check_complete(conn, indent_id: str, actor_id: str | None, company_id: str) -> bool:
    ind = db.row(conn, "SELECT * FROM indents WHERE id=?", (indent_id,))
    if ind["status"] not in LIVE_INDENT:
        return False
    its = items(conn, indent_id)
    if its and all(num(i["received"]) + num(i["closed_short"]) >= num(i["quantity"]) for i in its):
        conn.execute("UPDATE indents SET status='completed', completed_at=?, waiting_on=NULL, updated_at=? WHERE id=?", (now(), now(), indent_id))
        log(conn, "indent", indent_id, actor_id, "Completed: every item received or closed short")
        notify(conn, [ind["created_by"], ind["assigned_to"]], "Indent %s is complete" % ind["number"], "#/indents/" + indent_id, skip=actor_id)
        emit(conn, "indent.completed", "indent", indent_id, actor_id, company_id, number=ind["number"])
        return True
    return False
