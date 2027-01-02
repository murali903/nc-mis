"""Read side: what each person may see, and what they may do next on each record.

The server decides the list of available actions, so the screens never guess:
a button is shown only when the same rule would accept the click."""
from __future__ import annotations

import json
from decimal import Decimal

from . import core, db, indents as ind_svc, pos as po_svc
from .core import Ctx, NotFound, json_list, num, setting, today
from .domain import approvals, model, visibility
from .domain.hierarchy import chain_above, everyone_below, is_above
from .domain.model import IndentRef, RuleError


# --------------------------------------------------------------------------- visibility
def ref(i: dict) -> IndentRef:
    return IndentRef(i["id"], i["company_id"], i["site_id"], i["created_by"], i["status"], i["waiting_on"], i["assigned_to"],
                     frozenset(json_list(i["involved"])))


def sees_company(ctx: Ctx, perm: str) -> bool:
    return ctx.me.can(perm) or ctx.me.can(model.ADMIN)


def can_see_indent(ctx: Ctx, i: dict, below=None) -> bool:
    if i["status"] == "draft" and i["created_by"] != ctx.id:
        return ctx.me.can(model.ADMIN) or ctx.id in json_list(i["involved"])   # private until it is submitted
    return visibility.reason_can_see(ctx.me, ref(i), ctx.members, below) is not None


def po_indents(ctx: Ctx, p: dict) -> list:
    """The indents an order serves, the main one first. The extra ones are read once per request."""
    if not p["indent_id"]:
        return []
    def load():
        out: dict = {}
        for r in db.rows(ctx.conn, "SELECT x.po_id, x.indent_id FROM po_indents x JOIN pos p ON p.id=x.po_id WHERE p.company_id=? ORDER BY x.indent_id", (ctx.company_id,)):
            out.setdefault(r["po_id"], []).append(r["indent_id"])
        return out
    return [p["indent_id"]] + [i for i in _memo(ctx, "po_indents", load).get(p["id"], []) if i != p["indent_id"]]


def can_see_po(ctx: Ctx, p: dict, below=None) -> bool:
    me = ctx.me
    if p["company_id"] != me.company_id:
        return False
    if p["status"] == "draft" and p["created_by"] != me.id:
        # a draft is private to its author; once it has been through approval, those who acted on it keep sight of it
        return me.can(model.ADMIN) or me.can(model.PO_CLOSE) or me.id in json_list(p["involved"])
    if p["created_by"] == me.id or p["waiting_on"] == me.id or me.id in json_list(p["involved"]):
        return True
    if sees_company(ctx, model.PO_VIEW_COMPANY) or me.can(model.PO_CREATE):
        return True
    if p["indent_id"]:
        m = _memo(ctx, "indent_rows", lambda: {x["id"]: x for x in db.rows(ctx.conn, "SELECT * FROM indents WHERE company_id=?", (me.company_id,))})
        for iid in po_indents(ctx, p):
            i = m.get(iid) or db.row(ctx.conn, "SELECT * FROM indents WHERE id=?", (iid,))
            if i and can_see_indent(ctx, i, below):
                return True
        return False
    below = below if below is not None else everyone_below(me.id, ctx.members)
    return p["site_id"] in me.site_ids or p["created_by"] in below


def can_see_lp(ctx: Ctx, lp: dict) -> bool:
    me = ctx.me
    if lp["company_id"] != me.company_id:
        return False
    if me.id in (lp["recorded_by"], lp["waiting_on"], lp["decided_by"]) or lp["site_id"] in me.site_ids:
        return True
    return sees_company(ctx, model.PO_VIEW_COMPANY) or lp["recorded_by"] in everyone_below(me.id, ctx.members)


def rates_visible(ctx: Ctx) -> bool:
    return any(ctx.me.can(p) for p in (model.PO_CREATE, model.PO_APPROVE, model.PO_VIEW_COMPANY, model.INDENT_APPROVE, model.ADMIN))


def name(ctx: Ctx, mid) -> str | None:
    m = ctx.members.get(mid) if mid else None
    return m.name if m else None


# --------------------------------------------------------------------------- shared pieces
def _site_label(conn, sid):
    s = db.row(conn, "SELECT code, name FROM sites WHERE id=?", (sid,))
    return s


def _memo(ctx: Ctx, key: str, load) -> dict:
    """One query per request for a whole lookup table, instead of one per row of a list."""
    m = getattr(ctx, "_m_" + key, None)
    if m is None:
        m = load()
        setattr(ctx, "_m_" + key, m)
    return m


def _site(ctx: Ctx, sid) -> dict:
    m = _memo(ctx, "sites", lambda: {r["id"]: r for r in db.rows(ctx.conn, "SELECT id, code, name FROM sites")})
    if sid not in m:
        m[sid] = _site_label(ctx.conn, sid) or {"code": None, "name": None}
    return m[sid]


def _label(ctx: Ctx, table: str, col: str, rid):
    """Indent number, PO number or vendor name by id, from one query per request."""
    if not rid:
        return None
    m = _memo(ctx, table, lambda: {r["id"]: r[col] for r in db.rows(ctx.conn, "SELECT id, %s FROM %s WHERE company_id=?" % (col, table), (ctx.company_id,))})
    if rid not in m:
        r = db.row(ctx.conn, "SELECT %s FROM %s WHERE id=?" % (col, table), (rid,))
        m[rid] = r[col] if r else None
    return m[rid]


def _items(ctx: Ctx, indent_id) -> list[dict]:
    """Indent lines; a list page loads every indent's lines in one query first (see _load_items)."""
    m = getattr(ctx, "_m_items", None)
    if m is not None and indent_id in m:
        return m[indent_id]
    return ind_svc.items(ctx.conn, indent_id)


def _load_items(ctx: Ctx):
    m = {}
    for x in db.rows(ctx.conn, "SELECT ii.* FROM indent_items ii JOIN indents i ON i.id=ii.indent_id WHERE i.company_id=? ORDER BY ii.indent_id, ii.line_no", (ctx.company_id,)):
        m.setdefault(x["indent_id"], []).append(x)
    ctx._m_items = m


def _flagged(ctx: Ctx, gid) -> int:
    def load():
        m = {r["id"]: 0 for r in db.rows(ctx.conn, "SELECT id FROM grns WHERE company_id=?", (ctx.company_id,))}
        for r in db.rows(ctx.conn, "SELECT gi.grn_id, COUNT(*) AS n FROM grn_items gi JOIN grns g ON g.id=gi.grn_id WHERE g.company_id=? AND gi.condition<>'good' GROUP BY gi.grn_id", (ctx.company_id,)):
            m[r["grn_id"]] = r["n"]
        return m
    m = _memo(ctx, "flagged", load)
    if gid not in m:
        m[gid] = ctx.conn.execute("SELECT COUNT(*) FROM grn_items WHERE grn_id=? AND condition<>'good'", (gid,)).fetchone()[0]
    return m[gid]


def timeline(ctx: Ctx, etype: str, eid: str) -> list[dict]:
    out = db.rows(ctx.conn, "SELECT at, actor_id, action, remarks FROM timeline WHERE entity_type=? AND entity_id=? ORDER BY id", (etype, eid))
    for t in out:
        t["actor"] = name(ctx, t.pop("actor_id")) or "System"
    return out


def documents(ctx: Ctx, etype: str, eid: str) -> list[dict]:
    out = db.rows(ctx.conn, "SELECT id, category, filename, mime, size, uploaded_by, created_at, item_id FROM documents WHERE entity_type=? AND entity_id=? ORDER BY created_at", (etype, eid))
    for d in out:
        d["item"] = None
        if d["item_id"]:
            tbl = "indent_items" if etype == "indent" else "po_items"
            r = db.row(ctx.conn, "SELECT description FROM %s WHERE id=?" % tbl, (d["item_id"],))
            d["item"] = r["description"] if r else None
        d["uploader"] = name(ctx, d["uploaded_by"])
    return out


# --------------------------------------------------------------------------- indents
def _po_states(ctx: Ctx) -> dict:
    """indent id -> statuses of its live purchase orders, read once per request."""
    m = getattr(ctx, "_po_states", None)
    if m is None:
        m = {}
        for r in db.rows(ctx.conn, "SELECT indent_id, status FROM pos WHERE company_id=? AND indent_id IS NOT NULL AND status<>'cancelled' "
                                   "UNION ALL SELECT x.indent_id, p.status FROM po_indents x JOIN pos p ON p.id=x.po_id WHERE p.company_id=? AND p.status<>'cancelled'", (ctx.company_id, ctx.company_id)):
            m.setdefault(r["indent_id"], []).append(r["status"])
        ctx._po_states = m
    return m


def indent_stage(ctx: Ctx, i: dict, sent: bool) -> str | None:
    """The finer status the process documents draw: escalated to the MD, and the stage of the indent's purchase order."""
    if i["status"] == "pending_approval" and i["escalated_by"] and i["escalated_by"] != "[]":
        return "escalated"
    if i["status"] == "completed" and any(num(x["closed_short"]) > 0 for x in _items(ctx, i["id"])):
        return "closed_short"
    if i["status"] in ("approved", "in_procurement"):
        sts = _po_states(ctx).get(i["id"], [])
        for want, key in (("pending_approval", "po_pending"), ("approved", "po_approved"), ("draft", "po_draft")):
            if want in sts:
                return key
        if any(s in ("issued", "partially_fulfilled", "fulfilled") for s in sts):
            return "po_issued"
        if sent and i["status"] == "in_procurement":
            return "dispatched"
    return None


def bill_hidden(ctx: Ctx, document_id: str) -> bool:
    """A bill shows the price, so its file is only for those who see rates and the person who added it."""
    if rates_visible(ctx):
        return False
    b = db.row(ctx.conn, "SELECT recorded_by FROM indent_bills WHERE document_id=?", (document_id,))
    return bool(b and b["recorded_by"] != ctx.id)


def _indent_money(ctx: Ctx) -> dict:
    """indent id -> [value of issued purchase orders, bills without a PO], read once per request."""
    def load():
        out: dict = {}
        placed = "p.status IN ('issued','partially_fulfilled','fulfilled','closed')"
        for r in db.rows(ctx.conn, "SELECT indent_id, SUM(total) AS t FROM pos p WHERE company_id=? AND indent_id IS NOT NULL AND " + placed +
                                   " AND id NOT IN (SELECT po_id FROM po_indents) GROUP BY indent_id", (ctx.company_id,)):
            out.setdefault(r["indent_id"], [0, 0])[0] = round(r["t"] or 0, 2)
        # a combined order: each indent is charged for its own lines
        shares: dict = {}
        for r in db.rows(ctx.conn, "SELECT p.indent_id AS main, ii.indent_id AS own, pi.quantity, pi.rate, pi.gst_pct FROM po_items pi "
                                   "JOIN pos p ON p.id=pi.po_id LEFT JOIN indent_items ii ON ii.id=pi.indent_item_id "
                                   "WHERE p.company_id=? AND p.id IN (SELECT po_id FROM po_indents) AND " + placed, (ctx.company_id,)):
            iid = r["own"] or r["main"]
            shares[iid] = shares.get(iid, Decimal(0)) + po_svc.line_total(r)
        for iid, t in shares.items():
            row = out.setdefault(iid, [0, 0])
            row[0] = round(row[0] + float(t), 2)
        for r in db.rows(ctx.conn, "SELECT b.indent_id, SUM(b.amount) AS t FROM indent_bills b LEFT JOIN local_purchases l ON l.id=b.lp_id "
                                   "WHERE b.company_id=? AND COALESCE(l.status,'')<>'rejected' GROUP BY b.indent_id", (ctx.company_id,)):
            out.setdefault(r["indent_id"], [0, 0])[1] = round(r["t"] or 0, 2)
        return out
    return _memo(ctx, "indent_money", load)


def indent_row(ctx: Ctx, i: dict) -> dict:
    its = _items(ctx, i["id"])
    # progress is the average of each line's share done, so 10 bags of cement do not outweigh 2 tonnes of steel
    shares = [min((num(x["received"]) + num(x["closed_short"])) / num(x["quantity"]), Decimal(1)) for x in its if num(x["quantity"]) > 0]
    s = _site(ctx, i["site_id"])
    sent = any(num(x["dispatched"]) > 0 for x in its)
    po_value, bill_value = _indent_money(ctx).get(i["id"], (0, 0))
    amount = round(po_value + bill_value, 2) if rates_visible(ctx) else None
    return {"amount": amount or None, "id": i["id"], "number": i["number"], "status": i["status"], "stage": indent_stage(ctx, i, sent), "priority": i["priority"], "site_id": i["site_id"],
            "dispatch_source": i.get("dispatch_source"), "dispatch_expected": i.get("dispatch_expected"),
            "site": s["name"], "site_code": s["code"], "required_date": i["required_date"], "purpose": i["purpose"],
            "created_by": i["created_by"], "creator": name(ctx, i["created_by"]), "waiting_on": i["waiting_on"],
            "waiting_on_name": name(ctx, i["waiting_on"]), "assigned_to_name": name(ctx, i["assigned_to"]),
            "items": len(its), "progress": round(float(sum(shares) / len(shares) * 100)) if shares else 0, "created_at": i["created_at"],
            "submitted_at": i["submitted_at"], "updated_at": i["updated_at"], "first_item": its[0]["description"] if its else None,
            "overdue": bool(i["required_date"] and i["required_date"] < today().isoformat() and i["status"] in ("approved", "in_procurement"))}


def list_without_po(ctx: Ctx) -> list[dict]:
    """Indents where something was supplied without a purchase order, with the bills recorded for it."""
    bought = {r["indent_id"] for r in db.rows(ctx.conn, "SELECT DISTINCT x.indent_id FROM indent_items x JOIN indents i ON i.id=x.indent_id "
                                                         "WHERE i.company_id=? AND (x.dispatched>0 OR x.closed_short>0)", (ctx.company_id,))}
    bills: dict = {}
    for b in db.rows(ctx.conn, "SELECT b.indent_id, b.vendor_name, b.amount, b.recorded_by FROM indent_bills b LEFT JOIN local_purchases l ON l.id=b.lp_id "
                               "WHERE b.company_id=? AND COALESCE(l.status,'')<>'rejected'", (ctx.company_id,)):
        bills.setdefault(b["indent_id"], []).append(b)
    out = []
    for i in list_indents(ctx):
        if i["id"] not in bought and i["id"] not in bills:
            continue
        mine = bills.get(i["id"], [])
        seen = [b["amount"] for b in mine if rates_visible(ctx) or b["recorded_by"] == ctx.id]
        out.append({**i, "source": i["dispatch_source"] or ", ".join(sorted({b["vendor_name"] for b in mine})), "bills": len(mine),
                    "bill_amount": round(sum(seen), 2) if seen else None})
    return out


def list_indents(ctx: Ctx) -> list[dict]:
    below = everyone_below(ctx.id, ctx.members)
    rows = db.rows(ctx.conn, "SELECT * FROM indents WHERE company_id=? ORDER BY COALESCE(submitted_at, created_at) DESC", (ctx.company_id,))
    _load_items(ctx)
    return [indent_row(ctx, i) for i in rows if can_see_indent(ctx, i, below)]


def indent_actions(ctx: Ctx, i: dict) -> list[str]:
    me, a = ctx.me, []
    st = i["status"]
    mine = i["created_by"] == me.id
    if mine and st in ind_svc.EDITABLE:
        a += ["edit", "submit"] + (["delete"] if st == "draft" else [])
    if ind_svc.can_escalate_approved(ctx, i):
        a.append("escalate")
    if ind_svc.can_cancel_approved(ctx, i):
        a.append("cancel")
    if st == "pending_approval":
        if i["waiting_on"] == me.id and me.can(model.INDENT_APPROVE) and not mine:
            a += ["approve", "return", "reject"]
            try:
                approvals.escalation_target(me.id, model.INDENT_APPROVE, ctx.members)
                a.append("escalate")
            except RuleError:
                pass
        elif i["waiting_on"] and not mine and me.can(model.INDENT_APPROVE) and is_above(me.id, i["waiting_on"], ctx.members):
            a.append("take_over")
    if st in ind_svc.LIVE_INDENT and me.can(model.LOCAL_BUY) and not me.can(model.PO_CREATE) and i["assigned_to"] == me.id:
        if any(ind_svc.open_to_order(ctx.conn, x) > 0 for x in ind_svc.items(ctx.conn, i["id"])):
            a.append("dispatch")
    if st in ind_svc.LIVE_INDENT and me.can(model.PO_CREATE):
        its = ind_svc.items(ctx.conn, i["id"])
        buyer = i["assigned_to"] == me.id or me.can(model.PO_CLOSE)
        if buyer and any(ind_svc.open_to_order(ctx.conn, x) > 0 for x in its):
            a += ["create_po", "dispatch"]
        if me.can(model.PO_CLOSE):
            a.append("assign")
        if me.can(model.PO_CLOSE):
            a.append("close_short")
    if st in ind_svc.LIVE_INDENT and me.can(model.RECEIPT_RECORD) and i["site_id"] in me.site_ids:
        if any(num(x["dispatched"]) > num(x["dispatch_received"]) for x in ind_svc.items(ctx.conn, i["id"])):
            a.append("receive")
    from . import bills
    if bills.can_add(ctx, i, bills.bought_outside_po(ind_svc.items(ctx.conn, i["id"]))):
        a.append("add_bill")
    return a


def indent_detail(ctx: Ctx, indent_id: str) -> dict:
    i = db.row(ctx.conn, "SELECT * FROM indents WHERE id=? AND company_id=?", (indent_id, ctx.company_id))
    if not i or not can_see_indent(ctx, i):
        raise NotFound("Indent not found")
    out = indent_row(ctx, i)
    out["last_remarks"] = i["last_remarks"]
    money = _indent_money(ctx).get(indent_id, (0, 0)) if rates_visible(ctx) else (None, None)
    out["po_value"], out["bill_value"] = money
    out["assigned_to"] = i["assigned_to"]
    its = []
    for x in ind_svc.items(ctx.conn, indent_id):
        x["ordered"] = float(ind_svc.ordered_qty(ctx.conn, x["id"]))
        x["open_to_order"] = float(ind_svc.open_to_order(ctx.conn, x))
        x["in_transit"] = float(num(x["dispatched"]) - num(x["dispatch_received"]))
        its.append(x)
    out["items"] = its
    out["pos"] = [po_row(ctx, p) for p in db.rows(ctx.conn, "SELECT * FROM pos WHERE " + ind_svc.ON_INDENT + " ORDER BY created_at", (indent_id, indent_id)) if can_see_po(ctx, p)]
    out["grns"] = [grn_row(ctx, g) for g in db.rows(ctx.conn, "SELECT * FROM grns WHERE indent_id=? OR id IN (SELECT gi.grn_id FROM grn_items gi JOIN indent_items ii ON ii.id=gi.indent_item_id WHERE ii.indent_id=?) ORDER BY received_at DESC", (indent_id, indent_id))]
    out["version"] = i["updated_at"]
    out["documents"] = [d for d in documents(ctx, "indent", indent_id) if not bill_hidden(ctx, d["id"])]
    from . import bills as bill_svc
    bills = db.rows(ctx.conn, "SELECT b.*, l.number AS lp_number FROM indent_bills b LEFT JOIN local_purchases l ON l.id=b.lp_id "
                              "WHERE b.indent_id=? AND COALESCE(l.status,'')<>'rejected' ORDER BY b.bill_date, b.created_at", (indent_id,))
    out["bills"] = [{"id": b["id"], "vendor_name": b["vendor_name"], "bill_no": b["bill_no"], "bill_date": b["bill_date"],
                     "amount": b["amount"] if rates_visible(ctx) or b["recorded_by"] == ctx.id else None,
                     "recorded_by": name(ctx, b["recorded_by"]), "can_remove": ctx.me.can(model.PO_CLOSE) or b["recorded_by"] == ctx.id,
                     "lp_id": b["lp_id"], "lp_number": b["lp_number"],
                     "file": next((d for d in out["documents"] if d["id"] == b["document_id"]), None)} for b in bills]
    out["timeline"] = timeline(ctx, "indent", indent_id)
    from . import insights
    out["comments"] = insights.comments(ctx, "indent", indent_id)
    out["actions"] = indent_actions(ctx, i)
    out["local_choices"] = [{"id": x["id"], "number": x["number"], "vendor_name": x["vendor_name"], "bill_date": x["bill_date"],
                             "total": x["total"] if rates_visible(ctx) or x["recorded_by"] == ctx.id else None}
                            for x in bill_svc.local_choices(ctx, i)] if "add_bill" in out["actions"] else []
    return out


# --------------------------------------------------------------------------- purchase orders
def po_row(ctx: Ctx, p: dict) -> dict:
    s = _site(ctx, p["site_id"])
    v = _label(ctx, "vendors", "name", p["vendor_id"])
    served = [{"id": i, "number": _label(ctx, "indents", "number", i)} for i in po_indents(ctx, p)]
    ind = ", ".join(x["number"] or "Draft" for x in served) or None
    show = rates_visible(ctx)
    return {"id": p["id"], "number": p["number"], "status": p["status"], "indent_id": p["indent_id"], "indent_number": ind, "indents": served,
            "site": s["name"], "site_code": s["code"], "vendor": v, "vendor_id": p["vendor_id"],
            "total": p["total"] if show else None, "delivery_date": p["delivery_date"], "created_by": p["created_by"],
            "creator": name(ctx, p["created_by"]), "waiting_on": p["waiting_on"], "waiting_on_name": name(ctx, p["waiting_on"]),
            "created_at": p["created_at"], "issued_at": p["issued_at"], "updated_at": p["updated_at"],
            "approved_by_name": name(ctx, p.get("approved_by")), "needs_reapproval": bool(p.get("needs_reapproval")),
            "overdue": bool(p["delivery_date"] and p["delivery_date"] < today().isoformat() and p["status"] in ("issued", "partially_fulfilled"))}


def list_pos(ctx: Ctx) -> list[dict]:
    below = everyone_below(ctx.id, ctx.members)
    rows = db.rows(ctx.conn, "SELECT * FROM pos WHERE company_id=? ORDER BY created_at DESC", (ctx.company_id,))
    return [po_row(ctx, p) for p in rows if can_see_po(ctx, p, below)]


def po_actions(ctx: Ctx, p: dict) -> list[str]:
    me, a, st = ctx.me, [], p["status"]
    conn = ctx.conn
    owner = p["created_by"] == me.id or me.can(model.PO_CLOSE)
    if st == "draft" and me.can(model.PO_CREATE) and owner:
        a += ["edit", "cancel"]
        value = po_svc.value_for_limit(conn, p)
        try:
            r = approvals.po_route(me.id, value if value > 0 else Decimal(1), ctx.members)
            if r.approver:
                a.append("submit")
            if r.can_issue_directly and p["indent_id"] and me.can(model.PO_APPROVE) and not p.get("needs_reapproval"):
                a.append("issue")
        except RuleError:
            a.append("submit")
    if st == "approved" and me.can(model.PO_CREATE) and owner:
        a.append("issue")
    if st == "pending_approval":
        if p["waiting_on"] == me.id and p["created_by"] != me.id and me.can(model.PO_APPROVE):
            val = po_svc.value_for_limit(conn, p)
            can_up = any(b.can(model.PO_APPROVE) and b.covers(val) for b in chain_above(me.id, ctx.members))
            a += (["approve", "return", "reject"] if me.covers(val) else []) + (["escalate"] if can_up else [])
        elif p["waiting_on"] and p["created_by"] != me.id and me.can(model.PO_APPROVE) and is_above(me.id, p["waiting_on"], ctx.members) and me.covers(po_svc.value_for_limit(conn, p)):
            a.append("take_over")
    if st == "issued" and po_svc.can_amend(ctx, p) and not po_svc.received_anything(conn, p["id"]):
        a.append("amend")
    if st == "approved" and owner:
        a.append("cancel")
    if st in ("issued", "partially_fulfilled") and me.can(model.RECEIPT_RECORD) and p["site_id"] in me.site_ids:
        a.append("receive")
    if st in ("issued", "partially_fulfilled", "fulfilled") and me.can(model.PO_CLOSE):
        a.append("close")
    if not p["indent_id"] and st not in ("cancelled", "closed") and me.can(model.PO_CREATE):
        a.append("link_indent")
    if st in ("issued", "partially_fulfilled") and me.can(model.PO_CREATE):
        a.append("share")
    return a


def po_detail(ctx: Ctx, po_id: str) -> dict:
    p = db.row(ctx.conn, "SELECT * FROM pos WHERE id=? AND company_id=?", (po_id, ctx.company_id))
    if not p or not can_see_po(ctx, p):
        raise NotFound("Purchase order not found")
    out = po_row(ctx, p)
    show = rates_visible(ctx)
    its = po_svc.items(ctx.conn, po_id)
    bad = {}
    for r in db.rows(ctx.conn, "SELECT gi.po_item_id, gi.condition, SUM(gi.quantity) q FROM grn_items gi JOIN grns g ON g.id=gi.grn_id "
                     "WHERE g.po_id=? AND g.reversed_at IS NULL AND gi.condition IN ('damaged','rejected') GROUP BY gi.po_item_id, gi.condition", (po_id,)):
        bad.setdefault(r["po_item_id"], {})[r["condition"]] = float(r["q"] or 0)
    for x in its:
        x["damaged"] = bad.get(x["id"], {}).get("damaged", 0)
        x["rejected"] = bad.get(x["id"], {}).get("rejected", 0)
        x["line_total"] = float(po_svc.line_total(x).quantize(Decimal("0.01"))) if show else None
        if not show:
            x["rate"] = x["gst_pct"] = None
    asked = {}
    for served in out["indents"]:
        for r in db.rows(ctx.conn, "SELECT id, description FROM indent_items WHERE indent_id=?", (served["id"],)):
            asked[r["id"]] = (r["description"], served)
    for x in its:
        desc, served = asked.get(x["indent_item_id"], (None, None))
        x["indent_description"], x["indent_id"] = desc, served["id"] if served else None
        x["indent_number"] = served["number"] if served else None
    from . import mailer                              # imported here: mailer reads views through pdfdocs
    out["email_ready"] = mailer.settings() is not None
    out["items"] = its
    sub = sum((num(x["quantity"]) * num(x["rate"]) for x in db.rows(ctx.conn, "SELECT quantity, rate FROM po_items WHERE po_id=?", (po_id,))), Decimal(0))
    out.update({"remarks": p["remarks"], "terms": json.loads(p["terms"] or "{}"), "quotation_declaration": p["quotation_declaration"],
                "no_indent_reason": p["no_indent_reason"], "last_remarks": p["last_remarks"], "site_id": p["site_id"],
                "subtotal": float(sub) if show else None, "value_for_limit": float(po_svc.value_for_limit(ctx.conn, p)) if show else None})
    out["vendor_detail"] = db.row(ctx.conn, "SELECT * FROM vendors WHERE id=?", (p["vendor_id"],)) if p["vendor_id"] and show else None
    out["site_detail"] = db.row(ctx.conn, "SELECT s.*, o.name office_name, o.address office_address, o.city office_city, o.gstin office_gstin, o.phone office_phone, o.code office_code FROM sites s JOIN offices o ON o.id=s.office_id WHERE s.id=?", (p["site_id"],))
    out["company"] = db.row(ctx.conn, "SELECT * FROM companies WHERE id=?", (ctx.company_id,))
    out["office_id"] = p["office_id"]
    out["issuing_office"] = db.row(ctx.conn, "SELECT * FROM offices WHERE id=?", (p["office_id"],))
    from . import pdfdocs
    out.update(pdfdocs.po_parties(ctx.conn, out))
    out["version"] = p["updated_at"]
    out["documents"] = documents(ctx, "po", po_id)
    out["timeline"] = timeline(ctx, "po", po_id)
    from . import insights
    out["comments"] = insights.comments(ctx, "po", po_id)
    out["grns"] = [grn_row(ctx, g) for g in db.rows(ctx.conn, "SELECT * FROM grns WHERE po_id=? ORDER BY received_at DESC", (po_id,))]
    out["actions"] = po_actions(ctx, p)
    return out


# --------------------------------------------------------------------------- receipts
def grn_row(ctx: Ctx, g: dict) -> dict:
    s = _site(ctx, g["site_id"])
    po = _label(ctx, "pos", "number", g["po_id"])
    ind = _label(ctx, "indents", "number", g["indent_id"])
    flagged = _flagged(ctx, g["id"])
    return {"id": g["id"], "number": g["number"], "site": s["name"], "site_code": s["code"], "po_id": g["po_id"], "po_number": po,
            "indent_id": g["indent_id"], "indent_number": ind, "received_by": name(ctx, g["received_by"]),
            "received_at": g["received_at"], "flagged": flagged > 0, "challan_no": g["challan_no"],
            "reversed_at": g.get("reversed_at"), "reversed_by": name(ctx, g.get("reversed_by")), "reverse_reason": g.get("reverse_reason")}


def can_see_grn(ctx: Ctx, g: dict) -> bool:
    if g["company_id"] != ctx.company_id:
        return False
    if g["received_by"] == ctx.id or g["site_id"] in ctx.me.site_ids or sees_company(ctx, model.PO_VIEW_COMPANY) or ctx.me.can(model.PO_CREATE):
        return True
    if g["indent_id"]:
        i = db.row(ctx.conn, "SELECT * FROM indents WHERE id=?", (g["indent_id"],))
        return bool(i) and can_see_indent(ctx, i)
    return False


def list_grns(ctx: Ctx) -> list[dict]:
    return [grn_row(ctx, g) for g in db.rows(ctx.conn, "SELECT * FROM grns WHERE company_id=? ORDER BY received_at DESC", (ctx.company_id,)) if can_see_grn(ctx, g)]


def grn_detail(ctx: Ctx, grn_id: str) -> dict:
    g = db.row(ctx.conn, "SELECT * FROM grns WHERE id=? AND company_id=?", (grn_id, ctx.company_id))
    if not g or not can_see_grn(ctx, g):
        raise NotFound("Receipt not found")
    out = grn_row(ctx, g)
    out["remarks"] = g["remarks"]
    out["items"] = db.rows(ctx.conn, "SELECT description, unit, quantity, condition, note FROM grn_items WHERE grn_id=?", (grn_id,))
    out["documents"] = documents(ctx, "grn", grn_id)
    po = db.row(ctx.conn, "SELECT status FROM pos WHERE id=?", (g["po_id"],)) if g["po_id"] else None
    out["actions"] = ["reverse"] if (ctx.me.can(model.PO_CLOSE) and not g.get("reversed_at") and (not po or po["status"] not in ("closed", "cancelled"))) else []
    return out


def receivable(ctx: Ctx) -> list[dict]:
    """What a storekeeper can book in right now at their sites: open POs, and dispatched indents."""
    out = []
    if not ctx.me.site_ids:
        return out
    left = {x["po_id"]: x["n"] for x in db.rows(ctx.conn, "SELECT pi.po_id, COALESCE(SUM(pi.quantity-pi.received),0) AS n FROM po_items pi JOIN pos p ON p.id=pi.po_id "
                                                         "WHERE p.company_id=? AND p.status IN ('issued','partially_fulfilled') GROUP BY pi.po_id", (ctx.company_id,))}
    for p in db.rows(ctx.conn, "SELECT * FROM pos WHERE company_id=? AND status IN ('issued','partially_fulfilled') ORDER BY delivery_date", (ctx.company_id,)):
        if p["site_id"] in ctx.me.site_ids:
            r = po_row(ctx, p)
            r["kind"] = "po"
            r["outstanding"] = left.get(p["id"], 0)
            out.append(r)
    sent = {x["indent_id"]: x["n"] for x in db.rows(ctx.conn, "SELECT ii.indent_id, COALESCE(SUM(ii.dispatched-ii.dispatch_received),0) AS n FROM indent_items ii JOIN indents i ON i.id=ii.indent_id "
                                                             "WHERE i.company_id=? AND i.status IN ('approved','in_procurement') GROUP BY ii.indent_id", (ctx.company_id,))}
    for i in db.rows(ctx.conn, "SELECT * FROM indents WHERE company_id=? AND status IN ('approved','in_procurement')", (ctx.company_id,)):
        if i["site_id"] in ctx.me.site_ids:
            n = sent.get(i["id"], 0)
            if n > 0:
                r = indent_row(ctx, i)
                r["kind"] = "dispatch"
                r["outstanding"] = n
                out.append(r)
    return out


# --------------------------------------------------------------------------- local purchases
def lp_row(ctx: Ctx, lp: dict) -> dict:
    s = _site(ctx, lp["site_id"])
    return {"id": lp["id"], "number": lp["number"], "site": s["name"], "site_code": s["code"], "vendor_name": lp["vendor_name"], "bill_no": lp["bill_no"],
            "bill_date": lp["bill_date"], "total": lp["total"], "status": lp["status"], "recorded_by": name(ctx, lp["recorded_by"]),
            "waiting_on": lp["waiting_on"], "waiting_on_name": name(ctx, lp["waiting_on"]), "created_at": lp["created_at"]}


def list_lps(ctx: Ctx) -> list[dict]:
    return [lp_row(ctx, x) for x in db.rows(ctx.conn, "SELECT * FROM local_purchases WHERE company_id=? ORDER BY created_at DESC", (ctx.company_id,)) if can_see_lp(ctx, x)]


def lp_detail(ctx: Ctx, lp_id: str) -> dict:
    lp = db.row(ctx.conn, "SELECT * FROM local_purchases WHERE id=? AND company_id=?", (lp_id, ctx.company_id))
    if not lp or not can_see_lp(ctx, lp):
        raise NotFound("Local purchase not found")
    out = lp_row(ctx, lp)
    out.update({"reason": lp["reason"], "decision_remarks": lp["decision_remarks"], "decided_by": name(ctx, lp["decided_by"]), "decided_at": lp["decided_at"],
                "items": db.rows(ctx.conn, "SELECT description, unit, quantity, amount FROM local_purchase_items WHERE lp_id=?", (lp_id,)),
                "documents": documents(ctx, "lp", lp_id), "timeline": timeline(ctx, "lp", lp_id)})
    out["actions"] = ["approve", "reject"] if lp["status"] == "pending_approval" and lp["waiting_on"] == ctx.id and lp["recorded_by"] != ctx.id else []
    if (lp["status"] == "pending_approval" and lp["waiting_on"] and lp["waiting_on"] != ctx.id and lp["recorded_by"] != ctx.id
            and ctx.me.can(model.INDENT_APPROVE) and is_above(ctx.id, lp["waiting_on"], ctx.members)):
        out["actions"].append("take_over")
    return out


# --------------------------------------------------------------------------- dashboard and reports
def _day(stamp) -> str:
    """A stored time (UTC) or date as the India calendar day."""
    if not stamp:
        return ""
    s = str(stamp)
    if len(s) > 10:
        d = core.to_ist(s)
        return d.strftime("%Y-%m-%d") if d else s[:10]
    return s[:10]


def dashboard(ctx: Ctx, frm: str = "", to: str = "") -> dict:
    """frm and to (India days, either may be empty) narrow the counts and totals to a period. The work waiting
    on someone (approvals, deliveries to receive, overdue) is always shown in full."""
    me = ctx.me
    frm, to = (frm or "")[:10], (to or "")[:10]
    period = bool(frm or to)

    def within(stamp) -> bool:
        if not period:
            return True
        d = _day(stamp)
        return bool(d) and (not frm or d >= frm) and (not to or d <= to)
    indents = list_indents(ctx)
    pos = list_pos(ctx)
    lps = list_lps(ctx)
    waiting = {"indents": [i for i in indents if i["waiting_on"] == me.id and i["status"] == "pending_approval"],
               "pos": [p for p in pos if p["waiting_on"] == me.id and p["status"] == "pending_approval"],
               "local": [x for x in lps if x["waiting_on"] == me.id and x["status"] == "pending_approval"]}
    mine = {"drafts": [i for i in indents if i["created_by"] == me.id and i["status"] in ind_svc.EDITABLE],
            "po_drafts": [p for p in pos if p["created_by"] == me.id and p["status"] == "draft"]}
    buy = {}
    if me.can(model.PO_CREATE):
        buy = {"to_procure": [i for i in indents if i["status"] in ("approved", "in_procurement") and i["progress"] < 100],
               "to_issue": [p for p in pos if p["status"] == "approved"],
               "awaiting_delivery": [p for p in pos if p["status"] in ("issued", "partially_fulfilled")]}
    store = receivable(ctx) if me.can(model.RECEIPT_RECORD) else []
    p_ind = [i for i in indents if within(i["submitted_at"] or i["created_at"])]
    p_pos = [p for p in pos if within(p["issued_at"] or p["created_at"])]
    status_counts = {}
    for i in p_ind:
        status_counts[i["status"]] = status_counts.get(i["status"], 0) + 1
    po_counts = {}
    for p in p_pos:
        po_counts[p["status"]] = po_counts.get(p["status"], 0) + 1
    ids = [i["id"] for i in indents[:60]]
    recent = []
    if ids:
        recent = db.rows(ctx.conn, "SELECT t.at, t.actor_id, t.action, t.remarks, t.entity_type, t.entity_id FROM timeline t WHERE t.entity_type='indent' AND t.entity_id IN (%s) ORDER BY t.id DESC LIMIT 12" % ",".join("?" * len(ids)), ids)
        numbers = {i["id"]: i["number"] or "Draft" for i in indents}
        for r in recent:
            r["actor"] = name(ctx, r.pop("actor_id")) or "System"
            r["ref"] = numbers.get(r["entity_id"])
    import datetime as _dt
    month = core.ist().strftime("%Y-%m")
    month_ago = (core.ist() - _dt.timedelta(days=30)).strftime("%Y-%m-%d")
    grns = list_grns(ctx)
    seen = {i["id"] for i in indents}
    indent_bills = [b for b in db.rows(ctx.conn, "SELECT indent_id, amount, bill_date FROM indent_bills WHERE company_id=? AND lp_id IS NULL", (ctx.company_id,)) if b["indent_id"] in seen]
    live_po = [p for p in pos if p["status"] not in ("draft", "cancelled")]
    in_month = (lambda s: within(s)) if period else (lambda s: (s or "")[:7] == month)
    in_30 = (lambda s: within(s)) if period else (lambda s: _day(s) >= month_ago)
    more = {"period": period,
            "completed_indents": sum(1 for i in p_ind if i["status"] == "completed"),
            "indents_raised": len([i for i in p_ind if i["status"] != "draft"]),
            "pos_issued": sum(1 for p in p_pos if p["issued_at"] and p["status"] in COMMITTED),
            "my_drafts": sum(1 for i in indents if i["created_by"] == me.id and i["status"] == "draft"),
            "returned": sum(1 for i in indents if i["created_by"] == me.id and i["status"] in ("returned_for_revision", "rejected")),
            "overdue": sum(1 for i in indents if i["overdue"]) + sum(1 for p in pos if p["overdue"]),
            "to_issue": sum(1 for p in pos if p["status"] == "approved"),
            "awaiting_delivery": sum(1 for p in pos if p["status"] in ("issued", "partially_fulfilled")),
            "po_value_month": sum(p["total"] or 0 for p in live_po if p["status"] in COMMITTED and p["issued_at"] and in_month(_day(p["issued_at"]) if period else p["issued_at"])),
            # Bills bought without a PO count as ordered too; a rejected one does not.
            "local_value_month": sum(x["total"] or 0 for x in lps if x["status"] != "rejected" and in_month(x["bill_date"] or x["created_at"]))
            + sum(b["amount"] for b in indent_bills if in_month(b["bill_date"])),
            "receipts_30d": sum(1 for g in grns if not g.get("reversed_at") and in_30(g["received_at"])),
            "flagged_receipts": sum(1 for g in grns if g["flagged"] and not g.get("reversed_at") and (not period or within(g["received_at"]))),
            "local_pending": sum(1 for x in lps if x["status"] == "pending_approval"),
            "local_spend_30d": sum(x["total"] or 0 for x in lps if x["status"] != "rejected" and in_30(x["bill_date"] or x["created_at"])),
            "vendors": db.row(ctx.conn, "SELECT COUNT(*) n FROM vendors WHERE company_id=? AND active=1", (ctx.company_id,))["n"],
            "urgent": sum(1 for i in indents if i["priority"] == "urgent" and i["status"] not in ("completed", "rejected", "draft", "cancelled"))}
    return {"waiting": waiting, "mine": mine, "buy": buy, "more": more, "store": store, "indent_counts": status_counts, "po_counts": po_counts, "recent": recent,
            "overdue": {"indents": [i for i in indents if i["overdue"]], "pos": [p for p in pos if p["overdue"]]},
            "flagged": [g for g in grns if g["flagged"] and not g["reversed_at"]][:10],
            "totals": {"open_indents": sum(1 for i in indents if i["status"] not in ("completed", "rejected", "draft", "cancelled")),
                       "open_pos": sum(1 for p in pos if p["status"] in ("issued", "partially_fulfilled", "pending_approval", "approved")),
                       "po_value_open": sum(p["total"] or 0 for p in pos if p["status"] in ("issued", "partially_fulfilled")),
                       "po_value_pending": sum(p["total"] or 0 for p in pos if p["status"] in ("approved", "pending_approval"))}}


# Money counts as committed once the PO has gone to the vendor; approved-but-not-issued and pending are shown apart.
COMMITTED = ("issued", "partially_fulfilled", "fulfilled", "closed")


def _within(frm: str, to: str):
    """A test for 'this stored time falls in the period' (India days; an empty end is open)."""
    def test(stamp) -> bool:
        if not frm and not to:
            return True
        d = _day(stamp)
        return bool(d) and (not frm or d >= frm) and (not to or d <= to)
    return test


def reports(ctx: Ctx, frm: str = "", to: str = "") -> dict:
    """frm and to narrow the figures to indents raised, orders issued, receipts and bills in the period. What is
    still waiting (pending decisions, indent ageing) is always shown in full."""
    conn, cid = ctx.conn, ctx.company_id
    if not any(ctx.me.can(x) for x in (model.INDENT_APPROVE, model.PO_APPROVE, model.PO_CLOSE, model.ADMIN)):
        raise core.Forbidden("Reports are for approvers, the procurement manager and administrators")
    visible_i = {i["id"]: i for i in list_indents(ctx)}
    visible_p = {p["id"]: p for p in list_pos(ctx) if p["status"] not in ("cancelled", "draft")}
    within = _within((frm or "")[:10], (to or "")[:10])
    all_i, all_p = visible_i, visible_p
    visible_i = {k: i for k, i in all_i.items() if within(i["submitted_at"] or i["created_at"])}
    visible_p = {k: p for k, p in all_p.items() if within(p["issued_at"] or p["created_at"])}
    by_status = {}
    for i in visible_i.values():
        by_status[i["status"]] = by_status.get(i["status"], 0) + 1
    cycle = [r for r in db.rows(conn, "SELECT id, submitted_at, completed_at FROM indents WHERE company_id=? AND completed_at IS NOT NULL AND submitted_at IS NOT NULL", (cid,)) if r["id"] in visible_i]
    import datetime as dt
    days = []
    for r in cycle:
        d = dt.datetime.fromisoformat(r["completed_at"]) - dt.datetime.fromisoformat(r["submitted_at"])
        days.append(d.total_seconds() / 86400)
    vendor, site, month = {}, {}, {}
    for p in visible_p.values():
        if p["total"] is None or p["status"] not in COMMITTED:
            continue
        vendor[p["vendor"] or "Not chosen"] = vendor.get(p["vendor"] or "Not chosen", 0) + p["total"]
        site[p["site"]] = site.get(p["site"], 0) + p["total"]
        m = (p["issued_at"] or p["created_at"] or "")[:7]
        month[m] = month.get(m, 0) + p["total"]
    pending = []
    for i in all_i.values():
        if i["status"] == "pending_approval":
            pending.append({"kind": "Indent", "id": i["id"], "number": i["number"], "since": i["submitted_at"], "waiting_on": i["waiting_on_name"], "site": i["site"], "link": "#/indents/" + i["id"]})
    for p in all_p.values():
        if p["status"] == "pending_approval":
            pending.append({"kind": "Purchase order", "id": p["id"], "number": p["number"], "since": p["updated_at"], "waiting_on": p["waiting_on_name"], "site": p["site"], "link": "#/pos/" + p["id"]})
    flagged = [g for g in list_grns(ctx) if g["flagged"] and not g["reversed_at"] and within(g["received_at"])]
    lp_total = sum(x["total"] for x in list_lps(ctx) if x["status"] != "rejected" and within(x["bill_date"] or x["created_at"]))
    inds = list(visible_i.values())
    by_month_i = {}
    for i in inds:
        if i["status"] != "draft":
            m = (i["submitted_at"] or i["created_at"])[:7]
            by_month_i[m] = by_month_i.get(m, 0) + 1
    po_status = {}
    for p in visible_p.values():
        if p["total"] is not None:
            po_status[p["status"]] = po_status.get(p["status"], 0) + p["total"]
    ids_with_po = {r["indent_id"] for r in db.rows(conn, "SELECT DISTINCT indent_id FROM pos WHERE company_id=? AND status<>'cancelled' AND indent_id IS NOT NULL", (cid,))}
    ids_with_po |= {r["indent_id"] for r in db.rows(conn, "SELECT DISTINCT x.indent_id FROM po_indents x JOIN pos p ON p.id=x.po_id WHERE p.company_id=? AND p.status<>'cancelled'", (cid,))}
    ids_sent = {r["indent_id"] for r in db.rows(conn, "SELECT DISTINCT indent_id FROM indent_items WHERE dispatched>0")}
    ids_recv = {r["indent_id"] for r in db.rows(conn, "SELECT DISTINCT indent_id FROM indent_items WHERE received>0")}
    sub = [i for i in inds if i["status"] != "draft"]
    appr = [i for i in sub if i["status"] in ("approved", "in_procurement", "completed")]
    funnel = [["Raised", len(sub)], ["Approved", len(appr)], ["Ordered or sent", sum(1 for i in appr if i["id"] in ids_with_po or i["id"] in ids_sent)],
              ["Material received", sum(1 for i in appr if i["id"] in ids_recv)], ["Completed", sum(1 for i in appr if i["status"] == "completed")]]
    hrs = []
    for r in db.rows(conn, "SELECT id, submitted_at, decided_at FROM indents WHERE company_id=? AND decided_at IS NOT NULL AND submitted_at IS NOT NULL", (cid,)):
        if r["id"] in visible_i:
            hrs.append((dt.datetime.fromisoformat(r["decided_at"]) - dt.datetime.fromisoformat(r["submitted_at"])).total_seconds() / 3600)
    cons = {}
    for i in inds:
        if i["status"] == "draft":
            continue
        for x in _items(ctx, i["id"]):
            k = (i["site_id"], x["description"].strip().lower(), x["unit"])
            c = cons.setdefault(k, {"site_id": i["site_id"], "site": i["site"], "description": x["description"].strip(), "unit": x["unit"], "asked": 0, "received": 0, "indents": 0})
            c["asked"] += num(x["quantity"]); c["received"] += num(x["received"]) + num(x["dispatched"]); c["indents"] += 1
    now = core.ist()
    aging = []
    for i in all_i.values():
        if i["status"] in ("completed", "rejected", "draft", "cancelled"):
            continue
        born = dt.datetime.fromisoformat((i["submitted_at"] or i["created_at"]).replace(" ", "T"))
        aging.append({"id": i["id"], "number": i["number"], "site": i["site"], "site_id": i["site_id"], "status": i["status"], "priority": i["priority"], "since": i["submitted_at"] or i["created_at"], "days": max((now - born).days, 0)})
    aging.sort(key=lambda a: -a["days"])
    srt = lambda d: sorted(([k, round(v, 2)] for k, v in d.items()), key=lambda kv: -kv[1])
    return {"indents_by_status": by_status, "avg_cycle_days": round(sum(days) / len(days), 1) if days else None, "completed_count": len(days),
            "po_by_vendor": srt(vendor), "po_by_site": srt(site), "po_by_month": sorted([k, round(v, 2)] for k, v in month.items()),
            "indents_by_month": sorted([k, c] for k, c in by_month_i.items()), "po_by_status": [[k, round(x, 2)] for k, x in po_status.items()],
            "funnel": funnel, "avg_approval_hours": round(sum(hrs) / len(hrs), 1) if hrs else None, "consumption": [dict(c, asked=float(c["asked"]), received=float(c["received"])) for c in sorted(cons.values(), key=lambda c: (c["description"].lower(), c["site"]))], "aging": aging, "pending": pending, "flagged_receipts": flagged, "local_purchase_total": lp_total}


def org(ctx: Ctx) -> dict:
    people = db.rows(ctx.conn, "SELECT id, name, email, phone, username, signup_pending, role_key, reports_to, po_limit, po_unlimited, active, updated_at FROM members WHERE company_id=? ORDER BY name", (ctx.company_id,))
    roles = {r["key"]: r["name"] for r in db.rows(ctx.conn, "SELECT key, name FROM roles WHERE company_id=?", (ctx.company_id,))}
    sites = {}
    for r in db.rows(ctx.conn, "SELECT ms.member_id, s.code FROM member_sites ms JOIN sites s ON s.id=ms.site_id JOIN members m ON m.id=ms.member_id WHERE m.company_id=?", (ctx.company_id,)):
        sites.setdefault(r["member_id"], []).append(r["code"])
    for p in people:
        p["role"] = roles.get(p["role_key"], p["role_key"])
        p["sites"] = sites.get(p["id"], [])
        p["site_ids"] = [r["site_id"] for r in db.rows(ctx.conn, "SELECT site_id FROM member_sites WHERE member_id=?", (p["id"],))]
        p["boss"] = name(ctx, p["reports_to"])
    return {"people": people}
