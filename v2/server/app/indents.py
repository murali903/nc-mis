"""Indent use-cases: each function is one action, run inside one transaction by the
API layer. It loads, checks the rules (in domain/), saves, notifies and logs."""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

from . import db
from .core import (rows_in, text, Ctx, Forbidden, NotFound, add_involved, clean, emit, get_or_404, json_list, log,
                   members_with, need, next_number, notify, now, num, parse_date, qty3, req, today)
from .domain import approvals, model
from .domain.hierarchy import is_above
from .domain.model import RuleError

EDITABLE = ("draft", "returned_for_revision", "rejected")
LIVE_INDENT = ("approved", "in_procurement")
# A purchase order serves one indent (pos.indent_id) or several (the others are in po_indents). Takes the indent id twice.
ON_INDENT = "(indent_id=? OR id IN (SELECT po_id FROM po_indents WHERE indent_id=?))"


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


MAX_QTY = Decimal("1000000")


def _items_in(raw, strict: bool) -> list[dict]:
    out = []
    for it in rows_in(raw):
        desc, unit = text(it.get("description"), "An item description", 300), text(it.get("unit"), "A unit", 30)
        n = len(out) + 1
        q = qty3(it.get("quantity"), "Item %d: quantity" % n)
        if not desc and not unit and q == 0:
            continue
        if q < 0:
            raise RuleError("Item %d: quantity cannot be negative" % n)
        if q > MAX_QTY:
            raise RuleError("Item %d: %s is more than any site would ask for. Check the quantity." % (n, format(q.normalize(), "f")))
        if strict:
            if not desc:
                raise RuleError("Item %d: description is required" % n)
            if q <= 0:
                raise RuleError("Item %d: quantity must be more than zero" % n)
            if not unit:
                raise RuleError("Item %d: unit is required" % n)
        out.append({"id": clean(it.get("id")) or None, "description": desc, "unit": unit, "quantity": float(q), "remarks": clean(it.get("remarks")) or None})
    return out


def _write_items(conn, indent_id: str, its: list[dict]) -> None:
    """Lines keep their ids across saves, so files tied to a line stay tied to it."""
    have = {r["id"] for r in db.rows(conn, "SELECT id FROM indent_items WHERE indent_id=?", (indent_id,))}
    keep = set()
    for n, it in enumerate(its, 1):
        if it.get("id") in have and it["id"] not in keep:
            conn.execute("UPDATE indent_items SET line_no=?, description=?, unit=?, quantity=?, remarks=? WHERE id=?",
                         (n, it["description"], it["unit"], it["quantity"], it["remarks"], it["id"]))
            keep.add(it["id"])
        else:
            conn.execute("INSERT INTO indent_items(id, indent_id, line_no, description, unit, quantity, remarks) VALUES (?,?,?,?,?,?,?)",
                         (db.new_id(), indent_id, n, it["description"], it["unit"], it["quantity"], it["remarks"]))
    gone = have - keep
    for iid in gone:
        conn.execute("UPDATE documents SET item_id=NULL WHERE item_id=?", (iid,))
        conn.execute("DELETE FROM indent_items WHERE id=?", (iid,))


def _changes(before: list[dict], after: list[dict]) -> list[str]:
    b = {i["description"].strip().lower(): i for i in before}
    a = {i["description"].strip().lower(): i for i in after}
    out = []
    for k, i in a.items():
        if k not in b:
            out.append("added %s %s %s" % (i["description"], format(num(i["quantity"]).normalize(), "f"), i["unit"]))
        elif num(b[k]["quantity"]) != num(i["quantity"]) or b[k]["unit"] != i["unit"]:
            out.append("%s %s %s to %s %s" % (i["description"], format(num(b[k]["quantity"]).normalize(), "f"), b[k]["unit"], format(num(i["quantity"]).normalize(), "f"), i["unit"]))
    out += ["removed %s" % i["description"] for k, i in b.items() if k not in a]
    return out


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
    if req_date:
        d = parse_date(req_date, "Required date")
        if d > today() + dt.timedelta(days=730):
            raise RuleError("The required date is more than two years away. Check the year.")
    priority = data.get("priority") if data.get("priority") in ("low", "normal", "urgent") else "normal"
    if indent_id:
        ind = load(ctx, indent_id)
        if ind["created_by"] != ctx.id:
            raise Forbidden("Only the person who raised an indent can edit it")
        if ind["status"] not in EDITABLE:
            raise RuleError("This indent can no longer be edited (it is %s)" % ind["status"].replace("_", " "))
        from .pos import check_version
        check_version(ind, data, "indent")
        before = items(conn, indent_id)
        new_site = clean(data.get("site_id"))
        if new_site and new_site != ind["site_id"]:
            _check_site(ctx, new_site)
            conn.execute("UPDATE indents SET site_id=? WHERE id=?", (new_site, indent_id))
        conn.execute("UPDATE indents SET required_date=?, purpose=?, priority=?, updated_at=? WHERE id=?",
                     (req_date, text(data.get("purpose"), "The purpose", 1000) or None, priority, now(), indent_id))
        if ind["status"] != "draft":
            ch = _changes(before, its)
            log(conn, "indent", indent_id, ctx.id, "Revised", ("Changes: " + "; ".join(ch)) if ch else "No change to the items")
        else:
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


def _same_day_twin(conn, ind: dict, its: list[dict]) -> str | None:
    key = sorted((i["description"].strip().lower(), float(i["quantity"]), i["unit"]) for i in its)
    for o in db.rows(conn, "SELECT id, number, submitted_at FROM indents WHERE created_by=? AND site_id=? AND id<>? AND number IS NOT NULL AND status NOT IN ('rejected','draft','cancelled')",
                     (ind["created_by"], ind["site_id"], ind["id"])):
        if not o["submitted_at"] or str(o["submitted_at"])[:10] < (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=20)).strftime("%Y-%m-%d"):
            continue
        other = sorted((x["description"].strip().lower(), float(x["quantity"]), x["unit"]) for x in items(conn, o["id"]))
        if other == key:
            return o["number"]
    return None


def submit(ctx: Ctx, indent_id: str, allow_duplicate: bool = False) -> dict:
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
    if not allow_duplicate:
        twin = _same_day_twin(conn, ind, its)
        if twin:
            raise RuleError("DUPLICATE: indent %s, raised today for the same site, has the same items. Submit anyway only if this is a separate requirement." % twin)
    approver = approvals.indent_approver(ctx.id, ctx.members)
    number = ind["number"] or next_number(conn, ctx.company_id, "IND", ind["site_id"])
    resub = ind["status"] != "draft"
    conn.execute("UPDATE indents SET status='pending_approval', number=?, waiting_on=?, submitted_at=?, escalated_by='[]', "
                 "last_remarks=?, updated_at=? WHERE id=?", (number, approver.id, now(), ind["last_remarks"] if resub else None, now(), indent_id))
    note = "Waiting on %s" % approver.name
    if resub:
        rev = db.row(conn, "SELECT remarks FROM timeline WHERE entity_type='indent' AND entity_id=? AND action='Revised' ORDER BY id DESC LIMIT 1", (indent_id,))
        note += ". Earlier reason: %s. %s" % (ind["last_remarks"] or "none", (rev or {}).get("remarks") or "No change to the items")
    log(conn, "indent", indent_id, ctx.id, "Resubmitted after revision" if resub else "Submitted for approval", note)
    site = db.row(conn, "SELECT name FROM sites WHERE id=?", (ind["site_id"],))["name"]
    notify(conn, [approver.id], "Indent %s%s for %s is waiting for your decision" % (number, " (revised)" if resub else "", site), "#/indents/" + indent_id)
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
    notify(ctx.conn, people, "Indent %s was %s by %s: %s" % (ind["number"], verb, ctx.me.name, clean(remarks)), "#/indents/" + ind["id"], skip=ctx.id)


def _qty_text(v) -> str:
    return format(num(v).normalize(), "f")


def _part_approval(ctx: Ctx, ind: dict, lines) -> list[str]:
    """The approver may cut a line's quantity or leave a line out. Each change needs a reason; the first asked
    quantity is kept beside the approved one. Returns a sentence for each change."""
    have = {x["id"]: x for x in items(ctx.conn, ind["id"])}
    changes, seen = [], set()
    for raw in rows_in(lines):
        x = have.get(clean(raw.get("id")))
        if not x:
            raise RuleError("A line in your decision does not belong to this indent")
        if x["id"] in seen:
            raise RuleError("A line appears twice in your decision")
        seen.add(x["id"])
        left_out = bool(raw.get("not_approved"))
        new = Decimal(0) if left_out else qty3(raw.get("quantity", x["quantity"]), "%s: approved quantity" % x["description"])
        if not left_out and new <= 0:
            raise RuleError("%s: the approved quantity must be more than zero. Tick 'Not approved' to leave the line out." % x["description"])
        if new > MAX_QTY:
            raise RuleError("%s: %s is more than any site would ask for. Check the quantity." % (x["description"], _qty_text(new)))
        old = qty3(x["quantity"])
        if new == old:
            continue
        note = text(raw.get("note"), "A note", 200)
        if not note:
            raise RuleError("Say why for %s: a line you change or leave out needs a reason" % x["description"])
        changes.append((x, new, note, left_out))
    kept = sum(1 for x in have.values() if x["id"] not in {c[0]["id"] for c in changes} and num(x["quantity"]) > 0) + sum(1 for c in changes if not c[3])
    if changes and kept == 0:
        raise RuleError("Every line is marked not approved. Reject the indent instead.")
    out = []
    for x, new, note, left_out in changes:
        ctx.conn.execute("UPDATE indent_items SET asked_quantity=COALESCE(asked_quantity, quantity), quantity=?, line_note=? WHERE id=?", (float(new), note, x["id"]))
        out.append("%s not approved (%s)" % (x["description"], note) if left_out else
                   "%s %s to %s %s (%s)" % (x["description"], _qty_text(x["quantity"]), _qty_text(new), x["unit"], note))
    return out


def approve(ctx: Ctx, indent_id: str, remarks: str, lines=None) -> dict:
    ind = _decide_prelude(ctx, indent_id, remarks, "approve")
    conn = ctx.conn
    changed = _part_approval(ctx, ind, lines) if lines else []
    detail = clean(remarks) + (". Approved in part: " + "; ".join(changed) if changed else "")
    # an approved indent that procurement had escalated keeps its buyer and goes straight back to them
    conn.execute("UPDATE indents SET status=?, waiting_on=NULL, decided_at=?, last_remarks=?, updated_at=? WHERE id=?",
                 ("in_procurement" if ind["assigned_to"] else "approved", now(), clean(remarks), now(), indent_id))
    add_involved(conn, "indents", indent_id, ctx.id)
    log(conn, "indent", indent_id, ctx.id, "Approved in part" if changed else "Approved", detail)
    _tell_outcome(ctx, ind, "approved in part" if changed else "approved", detail)
    buyers = [ind["assigned_to"]] if ind["assigned_to"] else [m.id for m in ctx.members.values() if m.can(model.PO_CLOSE)]
    notify(conn, buyers, "Indent %s is approved and ready for procurement" % ind["number"], "#/indents/" + indent_id, skip=ctx.id)
    emit(ctx, "indent.approved", "indent", indent_id, ctx.id, ctx.company_id, number=ind["number"])
    return load(ctx, indent_id)


def send_back(ctx: Ctx, indent_id: str, remarks: str, reject: bool) -> dict:
    ind = _decide_prelude(ctx, indent_id, remarks, "reject" if reject else "return")
    status, verb = ("rejected", "rejected") if reject else ("returned_for_revision", "returned for revision")
    # an earlier part approval (the indent came back for a fresh decision) is undone: the raiser sees what was first asked
    ctx.conn.execute("UPDATE indent_items SET quantity=asked_quantity, asked_quantity=NULL, line_note=NULL WHERE indent_id=? AND asked_quantity IS NOT NULL", (indent_id,))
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
    live = ctx.conn.execute("SELECT COUNT(*) FROM pos WHERE " + ON_INDENT + " AND status<>'cancelled'", (ind["id"], ind["id"])).fetchone()[0]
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
    if not ind["assigned_to"]:
        ctx.conn.execute("UPDATE indents SET assigned_to=? WHERE id=?", (ctx.id, ind["id"]))
    log(ctx.conn, "indent", ind["id"], ctx.id, "Sent back to %s for a fresh decision" % target.name, clean(remarks))
    notify(ctx.conn, [target.id], "Indent %s was escalated to you by %s for a fresh decision: %s" % (ind["number"], ctx.me.name, clean(remarks)), "#/indents/" + ind["id"])
    return load(ctx, ind["id"])


def can_cancel_approved(ctx: Ctx, ind: dict) -> bool:
    """The manager above the raiser can call off an approved indent while nothing has been ordered or sent against it."""
    me = ctx.me
    if ind["status"] not in LIVE_INDENT or not me.can(model.INDENT_APPROVE) or ind["created_by"] == me.id:
        return False
    if not is_above(me.id, ind["created_by"], ctx.members):
        return False
    live = ctx.conn.execute("SELECT COUNT(*) FROM pos WHERE " + ON_INDENT + " AND status<>'cancelled'", (ind["id"], ind["id"])).fetchone()[0]
    moved = ctx.conn.execute("SELECT COALESCE(SUM(dispatched+received),0) FROM indent_items WHERE indent_id=?", (ind["id"],)).fetchone()[0]
    return live == 0 and moved == 0


def cancel_approved(ctx: Ctx, indent_id: str, remarks: str) -> dict:
    ind = load(ctx, indent_id)
    if ind["status"] not in LIVE_INDENT:
        raise RuleError("Only an approved indent can be cancelled")
    if not ctx.me.can(model.INDENT_APPROVE) or ind["created_by"] == ctx.id or not is_above(ctx.id, ind["created_by"], ctx.members):
        raise Forbidden("Only the manager above the person who raised this indent can cancel it")
    if not clean(remarks):
        raise RuleError("Remarks are required to cancel an indent")
    if not can_cancel_approved(ctx, ind):
        raise RuleError("This indent already has an order or material against it. Cancel the orders and deal with the material first, or ask procurement to close it short.")
    ctx.conn.execute("UPDATE indents SET status='cancelled', waiting_on=NULL, last_remarks=?, updated_at=? WHERE id=?", (clean(remarks), now(), indent_id))
    add_involved(ctx.conn, "indents", indent_id, ctx.id)
    log(ctx.conn, "indent", indent_id, ctx.id, "Cancelled", clean(remarks))
    buyers = [ind["assigned_to"]] if ind["assigned_to"] else [m.id for m in ctx.members.values() if m.can(model.PO_CLOSE)]
    notify(ctx.conn, [ind["created_by"]] + json_list(ind["escalated_by"]) + buyers, "Indent %s was cancelled by %s: %s" % (ind["number"], ctx.me.name, clean(remarks)),
           "#/indents/" + indent_id, skip=ctx.id)
    emit(ctx, "indent.cancelled", "indent", indent_id, ctx.id, ctx.company_id, number=ind["number"])
    return load(ctx, indent_id)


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
    tell = json_list(ind["escalated_by"]) + ([ind["waiting_on"]] if ind["waiting_on"] not in json_list(ind["escalated_by"]) else [])
    ctx.conn.execute("UPDATE indents SET waiting_on=?, escalated_by=?, updated_at=? WHERE id=?", (ctx.id, json.dumps(tell), now(), indent_id))
    log(ctx.conn, "indent", indent_id, ctx.id, "Taken over from %s" % prev, clean(remarks))
    notify(ctx.conn, [ind["waiting_on"], ind["created_by"]], "%s took over indent %s from %s: %s" % (ctx.me.name, ind["number"], prev, clean(remarks)), "#/indents/" + indent_id, skip=ctx.id)
    return load(ctx, indent_id)


def check_buyer(ctx: Ctx, ind: dict) -> None:
    """A buyer works on the indents assigned to them; the procurement manager on any."""
    if ctx.me.can(model.PO_CLOSE):
        return
    if ind["assigned_to"] != ctx.id:
        who = ctx.members.get(ind["assigned_to"])
        raise Forbidden("Indent %s is %s. Ask the procurement manager to assign it to you." % (
            ind["number"], ("assigned to %s" % who.name) if who else "not assigned to anyone yet"))


def assign(ctx: Ctx, indent_id: str, buyer_id: str | None) -> dict:
    """The procurement manager hands an approved indent to a buyer (or takes it). The previous buyer is told
    and their unsent draft orders on it pass to the new buyer."""
    need(ctx, model.PO_CLOSE, "assign indents (the procurement manager does this)")
    ind = load(ctx, indent_id)
    if ind["status"] not in LIVE_INDENT:
        raise RuleError("Only an approved indent can be assigned")
    buyer_id = buyer_id or ctx.id
    buyer = ctx.members.get(buyer_id)
    if not buyer or not (buyer.can(model.PO_CREATE) or buyer.can(model.LOCAL_BUY)) or not buyer.active:
        raise RuleError("That person cannot handle procurement")
    old = ind["assigned_to"]
    if old == buyer_id:
        raise RuleError("Indent %s is already with %s" % (ind["number"], buyer.name))
    ctx.conn.execute("UPDATE indents SET assigned_to=?, status='in_procurement', updated_at=? WHERE id=?", (buyer_id, now(), indent_id))
    local = not buyer.can(model.PO_CREATE)
    log(ctx.conn, "indent", indent_id, ctx.id, ("Sent to %s for local purchase" if local else "Assigned to %s") % buyer.name, ("Previously with %s" % ctx.members[old].name) if old in ctx.members else None)
    notify(ctx.conn, [buyer_id], ("Indent %s: please buy this locally. Sent by %s" if local else "Indent %s was assigned to you by %s") % (ind["number"], ctx.me.name), "#/indents/" + indent_id, skip=ctx.id)
    if old and old != buyer_id:
        drafts = [] if local else db.rows(ctx.conn, "SELECT id FROM pos WHERE " + ON_INDENT + " AND created_by=? AND status='draft'", (indent_id, indent_id, old))
        for d in drafts:
            ctx.conn.execute("UPDATE pos SET created_by=?, updated_at=? WHERE id=?", (buyer_id, now(), d["id"]))
            log(ctx.conn, "po", d["id"], ctx.id, "Handed over to %s" % buyer.name, "The indent was reassigned")
        notify(ctx.conn, [old], "Indent %s was reassigned to %s%s" % (ind["number"], buyer.name, "; your %d draft order(s) on it passed to them" % len(drafts) if drafts else ""),
               "#/indents/" + indent_id, skip=ctx.id)
    return load(ctx, indent_id)


def start_procurement(conn, ind: dict, actor_id: str) -> None:
    """Called when the first PO or dispatch happens on an approved indent."""
    if ind["status"] == "approved":
        conn.execute("UPDATE indents SET status='in_procurement', assigned_to=COALESCE(assigned_to, ?), updated_at=? WHERE id=?",
                     (actor_id, now(), ind["id"]))


def dispatch(ctx: Ctx, indent_id: str, lines: list[dict], remarks: str, source: str = "", expected_date: str = "") -> dict:
    """Material sent to site without a purchase order."""
    if not ctx.me.can(model.LOCAL_BUY):
        need(ctx, model.PO_CREATE, "dispatch material")
    conn = ctx.conn
    ind = load(ctx, indent_id)
    if ind["status"] not in LIVE_INDENT:
        raise RuleError("Only an approved indent can be dispatched against")
    check_buyer(ctx, ind)
    site = db.row(conn, "SELECT name, active FROM sites WHERE id=?", (ind["site_id"],))
    if not site["active"]:
        raise RuleError("%s is not active: nothing can be sent to it" % site["name"])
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
    for ln in rows_in(lines, "lines"):
        q = qty3(ln.get("quantity"))
        if q == 0:
            continue
        item = db.row(conn, "SELECT * FROM indent_items WHERE id=? AND indent_id=?", (clean(ln.get("item_id")), indent_id))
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
    log(conn, "indent", indent_id, ctx.id, "Dispatched to site without a PO" if ctx.me.can(model.PO_CREATE) else "Bought locally and sent to stores", "From %s, expected %s. %s" % (clean(source), clean(expected_date)[:10], clean(remarks)))
    keepers = [m.id for m in ctx.members.values() if m.can(model.RECEIPT_RECORD) and ind["site_id"] in m.site_ids]
    notify(conn, keepers + [ind["created_by"]], "Material for indent %s is on its way to site" % ind["number"], "#/indents/" + indent_id, skip=ctx.id)
    managers = [m.id for m in ctx.members.values() if m.can(model.PO_CLOSE)]
    notify(conn, managers, "%s sent material without a PO on indent %s (from %s)" % (ctx.me.name, ind["number"], clean(source)), "#/indents/" + indent_id, skip=ctx.id)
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
