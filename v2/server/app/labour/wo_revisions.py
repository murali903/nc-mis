"""Revising an issued work order (requirements section 5, "PO revision").

A revision is a new approved version of the same work order: the number does not change and the old
versions stay visible. What can change: item rates and quantities, new items, removing items with
nothing billed, validity, expected strength, weekly advance per person, SD percentage, terms. The
vendor and the work head cannot: cancel and raise a new work order instead.

The QS or PM prepares the revision, the PM submits it with a reason, and it is approved the same way a
work order is: up the reporting line, by the first person whose limit covers the NEW value (decision
A1). Until then the current version stays in force everywhere: entry, payment lists and bills never
read a revision that is not approved. On approval the revision number goes up (R1, R2...).

Rules kept here:
  * an item's quantity cannot go below what has been billed, and an item with something billed is not removed
  * a revision is not approved while an RA bill of the work order is waiting for approval
  * "apply to earlier quantity" makes the next RA bill carry a rate-difference line (bills.py reads it)
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from .. import core, db
from ..core import Ctx, Forbidden, NotFound
from ..domain.model import RuleError
from . import access as acc
from . import inputs, team
from . import work_orders as wo_mod
from .rules import routing, scope
from .rules import wo_state as ws

ENTITY = "lb_wo"
OPEN = ("draft", "pending_approval")
FIELDS = (("validity_months", "Validity (months)"), ("expected_strength", "Expected strength"), ("weekly_advance_per_person", "Weekly advance per person (Rs.)"),
          ("sd_pct", "Security deposit (%)"), ("terms", "Terms and scope"))


# ------------------------------------------------------------------ loading
def _open_rev(ctx: Ctx, wo: dict) -> dict | None:
    """The revision being prepared or waiting for approval, if there is one."""
    if not wo.get("current_revision_id"):
        return None
    return db.row(ctx.conn, "SELECT * FROM lb_wo_revisions WHERE wo_id=? AND id<>? AND status IN ('draft', 'pending_approval') ORDER BY revision_no DESC LIMIT 1",
                  (wo["id"], wo["current_revision_id"]))


def _key(i: dict) -> tuple:
    return (i["basis"], i["sub_head_id"] or i["labour_category_id"])


def billed(ctx: Ctx, wo_id: str) -> dict:
    """Quantity already billed in approved RA bills, per item: {(basis, sub-head or category id): quantity}."""
    out: dict[tuple, Decimal] = {}
    for r in db.rows(ctx.conn, """SELECT l.basis, l.sub_head_id, l.labour_category_id, l.quantity FROM lb_bill_lines l JOIN lb_bills b ON b.id=l.bill_id
                                  WHERE b.wo_id=? AND b.status='approved' AND l.part='a'""", (wo_id,)):
        k = (r["basis"], r["sub_head_id"] or r["labour_category_id"])
        out[k] = out.get(k, Decimal(0)) + Decimal(str(r["quantity"]))
    return out


def _bill_waiting(ctx: Ctx, wo_id: str) -> dict | None:
    return db.row(ctx.conn, "SELECT number FROM lb_bills WHERE wo_id=? AND status IN ('submitted', 'certified')", (wo_id,))


def may_start(ctx: Ctx, a: scope.Access, wo: dict) -> bool:
    return bool(a.any and wo["status"] == ws.ACTIVE and a.can(scope.WO_DRAFT, wo["site_id"]) and not _open_rev(ctx, wo))


def _value(ctx: Ctx, rev: dict) -> Decimal:
    return ws.total(wo_mod._items(ctx, rev["id"]))


# ------------------------------------------------------------------ reading
def history(ctx: Ctx, wo: dict) -> list[dict]:
    """Every approved version, oldest first."""
    rows = db.rows(ctx.conn, "SELECT * FROM lb_wo_revisions WHERE wo_id=? AND status IN ('approved', 'superseded') ORDER BY revision_no", (wo["id"],))
    return [{"revision_no": r["revision_no"], "value": float(r["value"]), "reason": r["reason"] or ("Original work order" if r["revision_no"] == 0 else None),
             "approved_by_name": wo_mod._name(ctx, r["approved_by"]), "approved_at": r["approved_at"], "current": r["id"] == wo["current_revision_id"]} for r in rows]


def _item_out(i: dict) -> dict:
    return {"basis": i["basis"], "basis_name": ws.BASIS_NAMES[i["basis"]], "sub_head_id": i["sub_head_id"], "labour_category_id": i["labour_category_id"],
            "name": i["sub_head_name"] if i["basis"] == ws.PRW else i["category_name"], "unit": i["unit"], "hours_per_day": i["hours_per_day"],
            "quantity": float(i["quantity"]), "rate": float(i["rate"]), "amount": float(ws.amount(i["quantity"], i["rate"]))}


def compare(ctx: Ctx, cur: dict, new: dict) -> dict:
    """Old and new values side by side: the terms that differ, the items that differ, and the change in value."""
    changes = []
    for k, label in FIELDS:
        a, b = cur[k], new[k]
        same = (Decimal(str(a)) == Decimal(str(b))) if a is not None and b is not None and k != "terms" else a == b
        if not same:
            changes.append({"field": k, "label": label, "old": a if k == "terms" or a is None else float(a), "new": b if k == "terms" or b is None else float(b)})
    if cur["expiry_date"] != new["expiry_date"]:
        changes.append({"field": "expiry_date", "label": "Valid until", "old": cur["expiry_date"], "new": new["expiry_date"]})
    old_items = {_key(i): i for i in wo_mod._items(ctx, cur["id"])}
    new_items = {_key(i): i for i in wo_mod._items(ctx, new["id"])}
    items = []
    for k in list(old_items) + [k for k in new_items if k not in old_items]:
        o, n = old_items.get(k), new_items.get(k)
        if o and n and Decimal(str(o["quantity"])) == Decimal(str(n["quantity"])) and Decimal(str(o["rate"])) == Decimal(str(n["rate"])) and o["hours_per_day"] == n["hours_per_day"]:
            continue
        ref = _item_out(n or o)
        items.append({"name": ref["name"], "basis_name": ref["basis_name"], "unit": ref["unit"], "change": "changed" if o and n else ("added" if n else "removed"),
                      "old": _item_out(o) if o else None, "new": _item_out(n) if n else None})
    old_value, new_value = ws.total(old_items.values()), ws.total(new_items.values())
    return {"changes": changes, "item_changes": items, "old_value": float(old_value), "new_value": float(new_value), "value_change": float(new_value - old_value)}


def pending_view(ctx: Ctx, a: scope.Access, wo: dict) -> dict | None:
    """The revision in progress, for the work order page. Nothing for someone who may not see money."""
    rev = _open_rev(ctx, wo)
    if not rev or (a.any and not a.sees_money(wo["site_id"])):
        return None
    cur = wo_mod._revision(ctx, wo)
    out = {"id": rev["id"], "revision_no": rev["revision_no"], "status": rev["status"], "status_name": "Draft" if rev["status"] == "draft" else "Waiting for approval",
           "reason": rev["reason"], "apply_to_earlier": bool(rev["apply_to_earlier"]), "waiting_on_name": wo_mod._name(ctx, rev["waiting_on"]),
           "created_by_name": wo_mod._name(ctx, rev["created_by"]), "submitted_by_name": wo_mod._name(ctx, rev["submitted_by"]), "submitted_at": rev["submitted_at"],
           "last_remarks": rev["last_remarks"], "validity_months": rev["validity_months"], "expected_strength": rev["expected_strength"],
           "weekly_advance_per_person": float(rev["weekly_advance_per_person"]) if rev["weekly_advance_per_person"] is not None else None,
           "sd_pct": float(rev["sd_pct"]) if rev["sd_pct"] is not None else None, "terms": rev["terms"], "items": [_item_out(i) for i in wo_mod._items(ctx, rev["id"])]}
    out.update(compare(ctx, cur, rev))
    actions = []
    site = wo["site_id"]
    if rev["status"] == "draft":
        if a.any and a.can(scope.WO_DRAFT, site):
            actions += ["edit", "discard"]
        if a.any and a.can(scope.WO_SUBMIT, site):
            actions.append("submit")
    elif _may_decide(ctx, rev, Decimal(str(out["new_value"]))):
        actions += ["approve", "return"]
    out["actions"] = actions
    return out


def _may_decide(ctx: Ctx, rev: dict, value: Decimal) -> bool:
    """The person it waits on, or someone above that person whose limit covers the value (who then decides in their place)."""
    if rev["waiting_on"] == ctx.id:
        return True
    try:
        routing.can_take_over(ctx.id, rev["waiting_on"], value, ctx.members, wo_mod.limits(ctx))
        return True
    except RuleError:
        return False


# ------------------------------------------------------------------ preparing
def _guard(ctx: Ctx, wo_id, action: str, what: str) -> tuple[scope.Access, dict]:
    wo = wo_mod._wo(ctx, wo_id)
    a = acc.load(ctx)
    acc.need(a, action, wo["site_id"], what)
    site = db.row(ctx.conn, "SELECT * FROM sites WHERE id=?", (wo["site_id"],))
    if team.project_status(site) != "active":
        raise RuleError("This project is %s, so no work order can be revised on it" % team.STATUS_NAMES[team.project_status(site)].lower())
    if wo["status"] != ws.ACTIVE:
        raise RuleError("Only an active work order can be revised. This one is %s." % ws.STATUS_NAMES[wo["status"]].lower())
    return a, wo


def save_draft(ctx: Ctx, wo_id, data: dict) -> dict:
    """Starts a revision of an active (or expired) work order, or changes the one being prepared."""
    a, wo = _guard(ctx, wo_id, scope.WO_DRAFT, "revise work orders")
    cur = wo_mod._revision(ctx, wo)
    rev = _open_rev(ctx, wo)
    if rev and rev["status"] != "draft":
        raise RuleError("Revision R%d is waiting for approval and cannot be changed" % rev["revision_no"])
    for locked in ("vendor_id", "work_head_id", "site_id"):
        if locked in data and data[locked] != wo[locked]:
            raise RuleError("The vendor and work head cannot change in a revision. Cancel the work order and raise a new one.")
    base = rev or cur
    _, terms = wo_mod._header(ctx, {k: data[k] for k in ("validity_months", "expected_strength", "weekly_advance_per_person", "sd_pct", "terms") if k in data}, wo, base)
    items = wo_mod._clean_items(ctx, data.get("items"), wo["work_head_id"]) if "items" in data else [dict(i) for i in wo_mod._items(ctx, base["id"])]
    done = billed(ctx, wo["id"])
    new_keys = {_key(i): i for i in items}
    for k, q in done.items():
        if q <= 0:
            continue
        if k not in new_keys:
            raise RuleError("An item with quantity already billed cannot be removed from the work order")
        if Decimal(str(new_keys[k]["quantity"])) < q:
            raise RuleError("Quantity cannot go below what is already billed (%s)" % wo_mod._q(q))
    reason = inputs.text(data["reason"] if "reason" in data else (rev["reason"] if rev else None), "Reason for the revision", 500)
    earlier = inputs.flag(data["apply_to_earlier"]) if "apply_to_earlier" in data else bool(rev and rev["apply_to_earlier"])
    now = core.now()
    if not rev:
        last = db.row(ctx.conn, "SELECT MAX(revision_no) n FROM lb_wo_revisions WHERE wo_id=?", (wo["id"],))["n"]
        rid = db.new_id()
        ctx.conn.execute("INSERT INTO lb_wo_revisions(id, wo_id, revision_no, status, created_by, created_at) VALUES (?,?,?,'draft',?,?)", (rid, wo["id"], last + 1, ctx.id, now))
        core.log(ctx.conn, ENTITY, wo["id"], ctx.id, "Revision R%d started" % (last + 1))
    else:
        rid = rev["id"]
    wo_mod._save_revision(ctx, rid, wo, terms, items)
    ctx.conn.execute("UPDATE lb_wo_revisions SET reason=?, apply_to_earlier=? WHERE id=?", (reason, 1 if earlier else 0, rid))
    return wo_mod._detail(ctx, a, wo_mod._wo(ctx, wo["id"]))


def discard(ctx: Ctx, wo_id) -> dict:
    a, wo = _guard(ctx, wo_id, scope.WO_DRAFT, "revise work orders")
    rev = _open_rev(ctx, wo)
    if not rev or rev["status"] != "draft":
        raise RuleError("There is no draft revision to discard")
    ctx.conn.execute("DELETE FROM lb_wo_items WHERE revision_id=?", (rev["id"],))
    ctx.conn.execute("DELETE FROM lb_wo_revisions WHERE id=?", (rev["id"],))
    core.log(ctx.conn, ENTITY, wo["id"], ctx.id, "Revision R%d discarded" % rev["revision_no"])
    return wo_mod._detail(ctx, a, wo_mod._wo(ctx, wo["id"]))


def submit(ctx: Ctx, wo_id) -> dict:
    """The PM sends the revision for approval. Within the PM's own limit (on the new value) it takes effect at once."""
    a, wo = _guard(ctx, wo_id, scope.WO_SUBMIT, "submit a work order revision")
    rev = _open_rev(ctx, wo)
    if not rev or rev["status"] != "draft":
        raise RuleError("There is no draft revision to submit")
    cur = wo_mod._revision(ctx, wo)
    if not rev["reason"]:
        raise RuleError("A reason for the revision is required")
    items = wo_mod._items(ctx, rev["id"])
    wo_mod._complete(ctx, wo, rev, items)
    diff = compare(ctx, cur, rev)
    if not diff["changes"] and not diff["item_changes"]:
        raise RuleError("Nothing is changed in this revision")
    value = ws.total(items)
    r = routing.route(ctx.id, value, ctx.members, wo_mod.limits(ctx))
    now = core.now()
    ctx.conn.execute("UPDATE lb_wo_revisions SET submitted_by=?, submitted_at=?, value=?, last_remarks=NULL WHERE id=?", (ctx.id, now, inputs.db_num(value), rev["id"]))
    change = "Value Rs. %s, was Rs. %s. Reason: %s" % (core.inr(value), core.inr(Decimal(str(diff["old_value"]))), rev["reason"])
    if r.direct:
        _apply(ctx, wo, cur, rev, ctx.id, "Revision R%d issued within own limit" % rev["revision_no"], change)
    else:
        ctx.conn.execute("UPDATE lb_wo_revisions SET status='pending_approval', waiting_on=? WHERE id=?", (r.approver.id, rev["id"]))
        core.add_involved(ctx.conn, "lb_work_orders", wo["id"], ctx.id)
        core.log(ctx.conn, ENTITY, wo["id"], ctx.id, "Revision R%d submitted for approval to %s" % (rev["revision_no"], r.approver.name), change)
        core.emit(ctx, "labour.wo.revision_submitted", ENTITY, wo["id"], ctx.id, ctx.company_id, number=wo["number"], revision_no=rev["revision_no"], value=float(value), approver=r.approver.id)
        core.notify(ctx.conn, [r.approver.id], "Revision R%d of work order %s (Rs. %s) is waiting for your approval" % (rev["revision_no"], wo["number"], core.inr(value)), wo_mod._link(wo["id"]))
    return wo_mod._detail(ctx, a, wo_mod._wo(ctx, wo["id"]))


def _apply(ctx: Ctx, wo: dict, cur: dict, rev: dict, by: str, action: str, remarks: str | None) -> None:
    now = core.now()
    ctx.conn.execute("UPDATE lb_wo_revisions SET status='superseded' WHERE id=?", (cur["id"],))
    ctx.conn.execute("UPDATE lb_wo_revisions SET status='approved', waiting_on=NULL, approved_by=?, approved_at=? WHERE id=?", (by, now, rev["id"]))
    ctx.conn.execute("UPDATE lb_work_orders SET current_revision_id=?, updated_at=? WHERE id=?", (rev["id"], now, wo["id"]))
    core.add_involved(ctx.conn, "lb_work_orders", wo["id"], by)
    core.log(ctx.conn, ENTITY, wo["id"], by, action, remarks)
    core.emit(ctx, "labour.wo.revised", ENTITY, wo["id"], by, ctx.company_id, number=wo["number"], revision_no=rev["revision_no"], old_value=float(cur["value"]),
              new_value=float(_value(ctx, rev)), reason=rev["reason"], apply_to_earlier=bool(rev["apply_to_earlier"]))
    wo_mod._tell_team(ctx, wo, "Work order %s is revised (R%d)" % (wo["number"], rev["revision_no"]))


def _pending(ctx: Ctx, wo_id) -> tuple[dict, dict, dict, Decimal]:
    wo = wo_mod._wo(ctx, wo_id)
    a = acc.load(ctx)
    if not (wo_mod._may_view(ctx, a, wo) or wo_mod._is_above_the_raiser(ctx, wo)):
        raise NotFound("Work order not found")
    rev = _open_rev(ctx, wo)
    if not rev or rev["status"] != "pending_approval":
        raise RuleError("No revision of this work order is waiting for approval")
    value = _value(ctx, rev)
    if not _may_decide(ctx, rev, value):
        raise Forbidden("This revision is waiting on %s" % (wo_mod._name(ctx, rev["waiting_on"]) or "someone else"))
    if team.project_status(db.row(ctx.conn, "SELECT * FROM sites WHERE id=?", (wo["site_id"],))) != "active":
        raise RuleError("This project is not active, so no revision can be decided on it")
    return wo, wo_mod._revision(ctx, wo), rev, value


def approve(ctx: Ctx, wo_id, remarks=None) -> dict:
    wo, cur, rev, value = _pending(ctx, wo_id)
    waiting = _bill_waiting(ctx, wo["id"])
    if waiting:
        raise RuleError("RA bill %s of this work order is waiting for approval. Decide the bill first, then the revision." % waiting["number"])
    done = billed(ctx, wo["id"])
    for i in wo_mod._items(ctx, rev["id"]):
        if Decimal(str(i["quantity"])) < done.get(_key(i), Decimal(0)):
            raise RuleError("%s: quantity is now below what has been billed. Return the revision." % (i["sub_head_name"] or i["category_name"]))
    note = inputs.text(remarks, "Remarks", 1000)
    _apply(ctx, wo, cur, rev, ctx.id, "Revision R%d approved" % rev["revision_no"], note)
    return wo_mod._detail(ctx, acc.load(ctx), wo_mod._wo(ctx, wo["id"]))


def send_back(ctx: Ctx, wo_id, remarks) -> dict:
    wo, cur, rev, value = _pending(ctx, wo_id)
    note = inputs.text(remarks, "A comment saying what to change", 1000, required=True)
    ctx.conn.execute("UPDATE lb_wo_revisions SET status='draft', waiting_on=NULL, last_remarks=? WHERE id=?", (note, rev["id"]))
    core.add_involved(ctx.conn, "lb_work_orders", wo["id"], ctx.id)
    core.log(ctx.conn, ENTITY, wo["id"], ctx.id, "Revision R%d returned" % rev["revision_no"], note)
    core.emit(ctx, "labour.wo.revision_returned", ENTITY, wo["id"], ctx.id, ctx.company_id, number=wo["number"], revision_no=rev["revision_no"], remarks=note)
    core.notify(ctx.conn, [rev["submitted_by"], rev["created_by"]], "Revision R%d of work order %s was returned by %s: %s" % (rev["revision_no"], wo["number"], ctx.me.name, note[:120]),
                wo_mod._link(wo["id"]), skip=ctx.id)
    return wo_mod._detail(ctx, acc.load(ctx), wo_mod._wo(ctx, wo["id"]))


def waiting(ctx: Ctx) -> list[dict]:
    """Revisions waiting on this person, as rows for the dashboard."""
    out = []
    for r in db.rows(ctx.conn, """SELECT r.revision_no, r.value, r.submitted_by, w.id, w.number, s.code, v.name vendor FROM lb_wo_revisions r JOIN lb_work_orders w ON w.id=r.wo_id
                                  JOIN sites s ON s.id=w.site_id JOIN lb_vendors v ON v.id=w.vendor_id
                                  WHERE w.company_id=? AND r.status='pending_approval' AND r.waiting_on=? AND w.current_revision_id IS NOT NULL AND r.id<>w.current_revision_id""",
                     (ctx.company_id, ctx.id)):
        out.append({"kind": "Work order revision", "number": "%s R%d" % (r["number"], r["revision_no"]), "what": "%s, %s" % (r["vendor"], r["code"]),
                    "who": wo_mod._name(ctx, r["submitted_by"]) or "", "value": float(r["value"]), "href": wo_mod._link(r["id"])})
    return out


def rate_differences(ctx: Ctx, wo_id: str, not_carried_by_other_than: str | None = None) -> list[dict]:
    """Approved revisions marked "apply to earlier quantity" whose rate difference no approved bill has carried yet.
    For each: the piece rate and manpower items whose rate changed against the version before, with old and new rate."""
    out = []
    revs = db.rows(ctx.conn, "SELECT * FROM lb_wo_revisions WHERE wo_id=? AND status IN ('approved', 'superseded') ORDER BY revision_no", (wo_id,))
    for prev, rev in zip(revs, revs[1:]):
        if not rev["apply_to_earlier"]:
            continue
        carried = db.row(ctx.conn, """SELECT 1 FROM lb_bill_lines l JOIN lb_bills b ON b.id=l.bill_id WHERE l.from_revision_id=? AND l.part='c' AND b.status='approved'""", (rev["id"],))
        if carried:
            continue
        old = {_key(i): i for i in wo_mod._items(ctx, prev["id"])}
        for i in wo_mod._items(ctx, rev["id"]):
            o = old.get(_key(i))
            if o and Decimal(str(o["rate"])) != Decimal(str(i["rate"])):
                out.append({"revision_id": rev["id"], "revision_no": rev["revision_no"], "approved_at": rev["approved_at"], "key": _key(i), "basis": i["basis"],
                            "sub_head_id": i["sub_head_id"], "labour_category_id": i["labour_category_id"], "name": i["sub_head_name"] or i["category_name"], "unit": i["unit"],
                            "old_rate": Decimal(str(o["rate"])), "new_rate": Decimal(str(i["rate"]))})
    return out
