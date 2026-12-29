"""Bills for material bought or sent without a purchase order, kept on the indent so its amount is visible."""
from __future__ import annotations

from . import db
from .core import Ctx, Forbidden, NotFound, clean, emit, log, money2, parse_date, today, inr
from .domain import model
from .domain.model import RuleError


def same_bill(conn, company_id: str, vendor: str, bill_no: str) -> str | None:
    """Where this shop's bill number is already recorded, so one bill is never counted twice."""
    if not clean(bill_no) or not clean(vendor):
        return None
    args = (company_id, clean(vendor).lower(), clean(bill_no).lower())
    r = db.row(conn, "SELECT i.number FROM indent_bills b JOIN indents i ON i.id=b.indent_id WHERE b.company_id=? AND lower(b.vendor_name)=? AND lower(b.bill_no)=?", args)
    if r:
        return "indent %s" % r["number"]
    r = db.row(conn, "SELECT number FROM local_purchases WHERE company_id=? AND lower(vendor_name)=? AND lower(bill_no)=? AND status<>'rejected'", args)
    return "local purchase %s" % r["number"] if r else None


def bought_outside_po(items: list[dict]) -> bool:
    """Some of it was sent without a PO, or closed short (typically because it was bought as a local purchase)."""
    return any(x["dispatched"] > 0 or x["closed_short"] > 0 for x in items)


def local_choices(ctx: Ctx, ind: dict) -> list[dict]:
    """Local purchases of this site not yet shown on any indent."""
    return db.rows(ctx.conn, "SELECT id, number, vendor_name, bill_no, bill_date, total, recorded_by FROM local_purchases l "
                             "WHERE l.company_id=? AND l.site_id=? AND l.status<>'rejected' AND NOT EXISTS (SELECT 1 FROM indent_bills b WHERE b.lp_id=l.id) "
                             "ORDER BY l.bill_date DESC, l.number DESC", (ctx.company_id, ind["site_id"]))


def can_add(ctx: Ctx, ind: dict, bought: bool) -> bool:
    if not bought or ind["status"] not in ("in_procurement", "completed"):
        return False
    if not (ctx.me.can(model.PO_CREATE) or ctx.me.can(model.LOCAL_BUY)):
        return False
    return ctx.me.can(model.PO_CLOSE) or ind["assigned_to"] == ctx.id


def add(ctx: Ctx, indent_id: str, data: dict) -> dict:
    from . import indents
    conn = ctx.conn
    ind = indents.load(ctx, indent_id)
    if not can_add(ctx, ind, bought_outside_po(indents.items(conn, indent_id))):
        raise Forbidden("Only the buyer of this indent or the procurement manager adds a bill, once something on it was supplied without a PO")
    if clean(data.get("lp_id")):
        return _link_local(ctx, ind, clean(data.get("lp_id")))
    amount = money2(data.get("amount"), "Bill amount")
    if amount <= 0:
        raise RuleError("The bill amount must be more than zero")
    vendor = clean(data.get("vendor_name")) or clean(ind.get("dispatch_source"))
    if not vendor:
        raise RuleError("Shop or vendor name is required")
    bill_no = clean(data.get("bill_no"))
    bill_date = parse_date(data.get("bill_date"), "Bill date") if clean(data.get("bill_date")) else today()
    if bill_date > today():
        raise RuleError("The bill date cannot be in the future")
    where = same_bill(conn, ctx.company_id, vendor, bill_no)
    if where:
        hint = ". Choose it under Local purchase instead" if where.startswith("local") else ""
        raise RuleError("Bill %s from %s is already recorded on %s%s" % (bill_no, vendor, where, hint))
    doc = db.row(conn, "SELECT * FROM documents WHERE id=? AND company_id=? AND uploaded_by=? AND entity_id IS NULL",
                 (clean(data.get("document_id")), ctx.company_id, ctx.id))
    if not doc:
        raise RuleError("Attach the bill (a photo or PDF)")
    bid = db.new_id()
    conn.execute("INSERT INTO indent_bills(id, company_id, indent_id, vendor_name, bill_no, bill_date, amount, document_id, recorded_by) VALUES (?,?,?,?,?,?,?,?,?)",
                 (bid, ctx.company_id, indent_id, vendor, bill_no or None, bill_date.isoformat(), float(amount), doc["id"], ctx.id))
    conn.execute("UPDATE documents SET entity_type='indent', entity_id=?, category='bill' WHERE id=?", (indent_id, doc["id"]))
    log(conn, "indent", indent_id, ctx.id, "Added a bill bought without a PO", "%s%s" % (vendor, ", bill " + bill_no if bill_no else ""))
    emit(ctx, "indent.bill_added", "indent", indent_id, ctx.id, ctx.company_id, amount=float(amount))
    return {"id": bid}


def _link_local(ctx: Ctx, ind: dict, lp_id: str) -> dict:
    """Shows a recorded local purchase on the indent. Its money is already in the month's totals."""
    lp = next((x for x in local_choices(ctx, ind) if x["id"] == lp_id), None)
    if not lp:
        raise RuleError("That local purchase is not available: it is rejected, of another site, or already on an indent")
    bid = db.new_id()
    ctx.conn.execute("INSERT INTO indent_bills(id, company_id, indent_id, vendor_name, bill_no, bill_date, amount, document_id, recorded_by, lp_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (bid, ctx.company_id, ind["id"], lp["vendor_name"], lp["bill_no"], lp["bill_date"], lp["total"], None, ctx.id, lp["id"]))
    log(ctx.conn, "indent", ind["id"], ctx.id, "Added a local purchase", "%s, %s" % (lp["number"], lp["vendor_name"]))
    emit(ctx, "indent.bill_added", "indent", ind["id"], ctx.id, ctx.company_id, amount=float(lp["total"]))
    return {"id": bid}


def remove(ctx: Ctx, indent_id: str, bill_id: str) -> None:
    from . import indents
    indents.load(ctx, indent_id)
    b = db.row(ctx.conn, "SELECT * FROM indent_bills WHERE id=? AND indent_id=? AND company_id=?", (clean(bill_id), indent_id, ctx.company_id))
    if not b:
        raise NotFound("Bill not found")
    if not (ctx.me.can(model.PO_CLOSE) or b["recorded_by"] == ctx.id):
        raise Forbidden("Only the person who added this bill or the procurement manager can remove it")
    ctx.conn.execute("DELETE FROM indent_bills WHERE id=?", (b["id"],))
    log(ctx.conn, "indent", indent_id, ctx.id, "Removed a bill", "%s. The attached file is kept." % b["vendor_name"])
    emit(ctx, "indent.bill_removed", "indent", indent_id, ctx.id, ctx.company_id, amount=b["amount"])
