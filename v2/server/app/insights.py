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
        spent = committed + local
        out.append({"id": s["id"], "code": s["code"], "name": s["name"], "budget": s["budget"], "committed": round(committed, 2), "pending": round(pending, 2), "received": round(received, 2),
                    "local": round(local, 2), "used_pct": round(spent / s["budget"] * 100, 1) if s["budget"] else None})
    return out


def vendor_stats(ctx: Ctx) -> dict:
    """Spend, on-time delivery and damage rate per vendor."""
    res = {}
    for v in db.rows(ctx.conn, "SELECT id FROM vendors WHERE company_id=?", (ctx.company_id,)):
        pos = db.rows(ctx.conn, "SELECT * FROM pos WHERE vendor_id=? AND status NOT IN ('draft','cancelled')", (v["id"],))
        spend = sum(p["total"] for p in pos)
        done = [p for p in pos if p["status"] in ("fulfilled", "closed")]
        on_time = 0
        for p in done:
            last = ctx.conn.execute("SELECT MAX(received_at) FROM grns WHERE po_id=?", (p["id"],)).fetchone()[0]
            if last and p["delivery_date"] and last[:10] <= p["delivery_date"]:
                on_time += 1
        grns = ctx.conn.execute("SELECT COUNT(*) FROM grns g JOIN pos p ON p.id=g.po_id WHERE p.vendor_id=?", (v["id"],)).fetchone()[0]
        bad = ctx.conn.execute("SELECT COUNT(DISTINCT g.id) FROM grns g JOIN pos p ON p.id=g.po_id JOIN grn_items gi ON gi.grn_id=g.id WHERE p.vendor_id=? AND gi.condition<>'good'", (v["id"],)).fetchone()[0]
        res[v["id"]] = {"orders": len(pos), "spend": round(spend, 2), "completed": len(done), "on_time_pct": round(on_time / len(done) * 100) if done else None,
                        "receipts": grns, "damaged_pct": round(bad / grns * 100) if grns else None}
    return res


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
