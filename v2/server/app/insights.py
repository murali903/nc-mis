"""Cross-cutting reads and small actions: site budgets, vendor performance, search,
item catalogue, comments and duplicating an indent."""
from __future__ import annotations

import datetime as dt

from . import db, indents as ind_svc, views
from .core import Ctx, Forbidden, NotFound, clean, log, notify, now, num, today
from .domain import model
from .domain.model import RuleError


def budgets(ctx: Ctx) -> list[dict]:
    """Per site: budget, what is committed on live purchase orders, what has arrived, local purchases."""
    if not (ctx.me.can(model.PO_VIEW_COMPANY) or ctx.me.can(model.INDENT_APPROVE) or ctx.me.can(model.ADMIN)):
        raise Forbidden("Budgets are for managers and procurement")
    out = []
    for s in db.rows(ctx.conn, "SELECT * FROM sites WHERE company_id=? AND active=1 ORDER BY name", (ctx.company_id,)):
        if not ctx.me.can(model.PO_VIEW_COMPANY) and not ctx.me.can(model.ADMIN) and s["id"] not in ctx.me.site_ids:
            continue
        committed = ctx.conn.execute("SELECT COALESCE(SUM(total),0) FROM pos WHERE site_id=? AND status IN ('issued','partially_fulfilled','fulfilled','closed')", (s["id"],)).fetchone()[0]
        pending = ctx.conn.execute("SELECT COALESCE(SUM(total),0) FROM pos WHERE site_id=? AND status IN ('pending_approval','approved')", (s["id"],)).fetchone()[0]
        received = ctx.conn.execute("SELECT COALESCE(SUM(pi.received*pi.rate*(1+pi.gst_pct/100.0)),0) FROM po_items pi JOIN pos p ON p.id=pi.po_id WHERE p.site_id=? AND p.status<>'cancelled'", (s["id"],)).fetchone()[0]
        local = ctx.conn.execute("SELECT COALESCE(SUM(total),0) FROM local_purchases WHERE site_id=? AND status<>'rejected'", (s["id"],)).fetchone()[0]
        local += ctx.conn.execute("SELECT COALESCE(SUM(b.amount),0) FROM indent_bills b JOIN indents i ON i.id=b.indent_id WHERE i.site_id=? AND b.lp_id IS NULL", (s["id"],)).fetchone()[0]
        spent = committed + local
        out.append({"id": s["id"], "code": s["code"], "name": s["name"], "budget": s["budget"], "committed": round(committed, 2), "pending": round(pending, 2), "received": round(received, 2),
                    "local": round(local, 2), "used_pct": round(spent / s["budget"] * 100, 1) if s["budget"] else None})
    return out


def vendor_stats(ctx: Ctx, frm: str = "", to: str = "") -> dict:
    """Spend, on-time delivery and damage rate per vendor, for orders issued in the period (all time if none).
    Reversed receipts do not count. Four queries for all vendors together."""
    within = views._within(frm, to)
    cid = ctx.company_id
    pos = [p for p in db.rows(ctx.conn, "SELECT id, vendor_id, status, total, delivery_date, issued_at, created_at FROM pos WHERE company_id=? AND vendor_id IS NOT NULL "
                                        "AND status NOT IN ('draft','cancelled')", (cid,)) if within(p["issued_at"] or p["created_at"])]
    last, grns_of = {}, {}
    for g in db.rows(ctx.conn, "SELECT id, po_id, received_at FROM grns WHERE company_id=? AND po_id IS NOT NULL AND reversed_at IS NULL", (cid,)):
        grns_of.setdefault(g["po_id"], []).append(g["id"])
        day = views._day(g["received_at"])
        if day > last.get(g["po_id"], ""):
            last[g["po_id"]] = day
    bad = {r["grn_id"] for r in db.rows(ctx.conn, "SELECT DISTINCT gi.grn_id FROM grn_items gi JOIN grns g ON g.id=gi.grn_id WHERE g.company_id=? AND gi.condition<>'good'", (cid,))}
    res = {v["id"]: {"orders": 0, "spend": 0, "completed": 0, "on_time": 0, "receipts": 0, "bad": 0}
           for v in db.rows(ctx.conn, "SELECT id FROM vendors WHERE company_id=?", (cid,))}
    for p in pos:
        r = res.get(p["vendor_id"])
        if r is None:
            continue
        r["orders"] += 1
        r["spend"] += p["total"] or 0
        if p["status"] in ("fulfilled", "closed"):
            r["completed"] += 1
            if last.get(p["id"]) and p["delivery_date"] and last[p["id"]] <= p["delivery_date"]:
                r["on_time"] += 1
        gs = grns_of.get(p["id"], [])
        r["receipts"] += len(gs)
        r["bad"] += sum(1 for g in gs if g in bad)
    return {vid: {"orders": r["orders"], "spend": round(r["spend"], 2), "completed": r["completed"],
                  "on_time_pct": round(r["on_time"] / r["completed"] * 100) if r["completed"] else None,
                  "receipts": r["receipts"], "damaged_pct": round(r["bad"] / r["receipts"] * 100) if r["receipts"] else None}
            for vid, r in res.items()}


def search(ctx: Ctx, q: str) -> list[dict]:
    q = clean(q).lower()
    if len(q) < 2:
        return []
    out = []
    descs = {}
    for r in db.rows(ctx.conn, "SELECT ii.indent_id, ii.description FROM indent_items ii JOIN indents i ON i.id=ii.indent_id WHERE i.company_id=?", (ctx.company_id,)):
        descs[r["indent_id"]] = descs.get(r["indent_id"], "") + " " + r["description"]
    for i in views.list_indents(ctx):
        hay = (" ".join(str(i.get(k) or "") for k in ("number", "site", "purpose", "creator", "priority", "required_date", "status")) + descs.get(i["id"], "")).lower()
        if q in hay:
            out.append({"kind": "Indent", "title": i["number"] or "Draft indent", "sub": "%s, %s" % (i["site"], i["first_item"] or ""), "status": i["status"], "link": "#/indents/" + i["id"]})
    for p in views.list_pos(ctx):
        hay = " ".join(str(p.get(k) or "") for k in ("number", "vendor", "site", "indent_number")).lower()
        if q in hay:
            out.append({"kind": "Purchase order", "title": p["number"] or "Draft PO", "sub": "%s, %s" % (p["vendor"] or "no vendor", p["site"]), "status": p["status"], "link": "#/pos/" + p["id"]})
    for g in views.list_grns(ctx):
        if q in (" ".join(str(g.get(k) or "") for k in ("number", "po_number", "indent_number", "site"))).lower():
            out.append({"kind": "Receipt", "title": g["number"], "sub": g["site"], "status": None, "link": "#/receipts/" + g["id"]})
    for l in views.list_lps(ctx):
        if q in (" ".join(str(l.get(k) or "") for k in ("number", "vendor_name", "bill_no", "site"))).lower():
            out.append({"kind": "Local purchase", "title": l["number"], "sub": "%s, bill %s" % (l["vendor_name"], l["bill_no"]), "status": None, "link": "#/local/" + l["id"]})
    for v in db.rows(ctx.conn, "SELECT id, name, category FROM vendors WHERE company_id=? AND (lower(name) LIKE ? OR lower(COALESCE(category,'')) LIKE ?)", (ctx.company_id, "%" + q + "%", "%" + q + "%")):
        out.append({"kind": "Vendor", "title": v["name"], "sub": v["category"] or "", "status": None, "link": "#/vendors"})
    return out[:30]


def catalogue(ctx: Ctx) -> list[dict]:
    """Descriptions and units already used, most used first, for autocomplete. Site staff see only their own sites' items."""
    if ctx.me.can(model.PO_CREATE) or ctx.me.can(model.PO_VIEW_COMPANY) or ctx.me.can(model.ADMIN) or ctx.me.can(model.INDENT_VIEW_COMPANY):
        return db.rows(ctx.conn, "SELECT description, unit, COUNT(*) n FROM (SELECT ii.description, ii.unit FROM indent_items ii JOIN indents i ON i.id=ii.indent_id WHERE i.company_id=? "
                       "UNION ALL SELECT pi.description, pi.unit FROM po_items pi JOIN pos p ON p.id=pi.po_id WHERE p.company_id=?) t GROUP BY description, unit ORDER BY n DESC, description LIMIT 400", (ctx.company_id, ctx.company_id))
    sites = sorted(ctx.me.site_ids) or [""]
    return db.rows(ctx.conn, "SELECT ii.description, ii.unit, COUNT(*) n FROM indent_items ii JOIN indents i ON i.id=ii.indent_id WHERE i.company_id=? AND (i.site_id IN (%s) OR i.created_by=?) "
                   "GROUP BY ii.description, ii.unit ORDER BY n DESC, ii.description LIMIT 400" % ",".join("?" * len(sites)), (ctx.company_id, *sites, ctx.id))


def add_comment(ctx: Ctx, etype: str, eid: str, body: str) -> dict:
    body = clean(body)
    if not body:
        raise RuleError("Write a comment first")
    if len(body) > 2000:
        raise RuleError("A comment can be at most 2000 characters")
    if etype == "indent":
        row = db.row(ctx.conn, "SELECT * FROM indents WHERE id=? AND company_id=?", (eid, ctx.company_id))
        ok = row and views.can_see_indent(ctx, row)
        label, link, people = (row or {}).get("number") or "draft indent", "#/indents/" + eid, [(row or {}).get("created_by"), (row or {}).get("waiting_on"), (row or {}).get("assigned_to")]
    else:
        row = db.row(ctx.conn, "SELECT * FROM pos WHERE id=? AND company_id=?", (eid, ctx.company_id))
        ok = row and views.can_see_po(ctx, row)
        label, link, people = (row or {}).get("number") or "draft PO", "#/pos/" + eid, [(row or {}).get("created_by"), (row or {}).get("waiting_on")]
    if not ok:
        raise NotFound("Record not found")
    ctx.conn.execute("INSERT INTO comments(entity_type, entity_id, author_id, body, at) VALUES (?,?,?,?,?)", (etype, eid, ctx.id, body, now()))
    notify(ctx.conn, people, "%s commented on %s" % (ctx.me.name, label), link, skip=ctx.id)
    return {"ok": True}


def comments(ctx: Ctx, etype: str, eid: str) -> list[dict]:
    out = db.rows(ctx.conn, "SELECT id, author_id, body, at FROM comments WHERE entity_type=? AND entity_id=? ORDER BY id", (etype, eid))
    for c in out:
        c["author"] = views.name(ctx, c.pop("author_id"))
    return out


def duplicate_indent(ctx: Ctx, indent_id: str) -> dict:
    src = ind_svc.load(ctx, indent_id)
    if not views.can_see_indent(ctx, src):
        raise NotFound("Indent not found")
    items = [{"description": x["description"], "unit": x["unit"], "quantity": x["quantity"], "remarks": x["remarks"]} for x in ind_svc.items(ctx.conn, indent_id)]
    site = src["site_id"] if src["site_id"] in ctx.me.site_ids else next(iter(ctx.me.site_ids), None)
    if not site:
        raise RuleError("You are not assigned to a site")
    return ind_svc.save_draft(ctx, {"site_id": site, "purpose": src["purpose"], "priority": src["priority"], "items": items})
