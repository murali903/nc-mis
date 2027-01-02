"""The labour home screen: what each role needs first (requirements, "Home screens").

  Managing Partner   items waiting for approval, this week's payment total per project, total advance
                     outstanding, projects with missing DLR
  PM and QS          today's DLR status, items returned or waiting, work orders on the watch list
  Site Engineer      today's entry (the screen opens it directly)
  Accounts           the payables queue and the last import

One answer carries a part for each role the person holds, so someone who is PM on one project and
Accounts for the company sees both. Money is removed for a Site Engineer like everywhere else.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from .. import core, db
from ..core import Ctx
from . import access as acc
from . import attendance as att
from . import inbox, register as reg, tally, team, wo_revisions
from . import work_orders as wo_mod
from .rules import payments as pr
from .rules import scope
from .rules import wo_state as ws

ZERO = Decimal(0)
EXPIRY_WATCH_DAYS = 30
BILLED_WATCH_PCT = Decimal(90)


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def _active_sites(ctx: Ctx, a: scope.Access, only=None) -> list[dict]:
    return [s for s in db.rows(ctx.conn, "SELECT * FROM sites WHERE company_id=? ORDER BY code", (ctx.company_id,))
            if a.sees_project(s["id"]) and team.project_status(s) != "closed" and (only is None or s["id"] in only)]


def _week_payments(ctx: Ctx, sites: list[dict], today: dt.date) -> list[dict]:
    """The latest weekly payment list of each project, if it ends within the last ten days: its total and where it stands."""
    out = []
    since = (today - dt.timedelta(days=10)).isoformat()
    for s in sites:
        p = db.row(ctx.conn, "SELECT * FROM lb_payment_lists WHERE site_id=? AND period_to>=? ORDER BY period_to DESC LIMIT 1", (s["id"], since))
        if not p:
            continue
        total = sum((pr.payable(r["actual_amount"], r["hold"]) for r in db.rows(ctx.conn, "SELECT actual_amount, hold FROM lb_payment_rows WHERE list_id=?", (p["id"],))), ZERO)
        out.append({"site_id": s["id"], "project_code": s["code"], "project_name": s["name"], "list_id": p["id"], "number": p["number"], "period_from": p["period_from"],
                    "period_to": p["period_to"], "status": p["status"], "status_name": pr.STATUS_NAMES[p["status"]], "list_total": float(total)})
    return out


def _advance_outstanding(ctx: Ctx, sites: list[dict]) -> list[dict]:
    out = []
    for s in sites:
        r = db.row(ctx.conn, "SELECT COALESCE(SUM(paid_amount), 0) p, COALESCE(SUM(recovered_amount), 0) r FROM lb_advances WHERE site_id=? AND status='paid'", (s["id"],))
        left = _d(r["p"]) - _d(r["r"])
        if left > 0:
            out.append({"site_id": s["id"], "project_code": s["code"], "project_name": s["name"], "advance_outstanding": float(left)})
    return out


def _missing(ctx: Ctx, sites: list[dict], today: dt.date) -> list[dict]:
    out = []
    for s in sites:
        if team.project_status(s) != "active":
            continue
        days = reg.missing_for(ctx, s, today)
        if days:
            out.append({"site_id": s["id"], "project_code": s["code"], "project_name": s["name"], "days": len(days), "latest": max(d["day"] for d in days),
                        "dates": sorted(d["day"] for d in days)[-7:]})
    return out


def _dlr_today(ctx: Ctx, sites: list[dict], today: dt.date) -> list[dict]:
    """One line per project for today: how many engineers have entered, and whether the day is confirmed."""
    out = []
    for s in sites:
        if not db.row(ctx.conn, "SELECT 1 FROM lb_work_orders WHERE site_id=? AND status='active' LIMIT 1", (s["id"],)):
            continue
        state = reg._day_states(ctx, s["id"], today, today).get(today.isoformat())
        engineers, _, _ = att.engineer_rows(ctx, s["id"], today)
        with_work = [e for e in engineers if e["assigned"]]
        out.append({"site_id": s["id"], "project_code": s["code"], "project_name": s["name"], "day": today.isoformat(),
                    "shown_status": state["shown_status"] if state else "not_entered", "status_name": state["status_name"] if state else "Not entered",
                    "engineers_done": len([e for e in with_work if e["done"]]), "engineers_pending": len([e for e in with_work if not e["done"]]),
                    "pending_names": [e["name"] for e in with_work if not e["done"]][:6]})
    return out


def _returned(ctx: Ctx, a: scope.Access, site_ids: set) -> list[dict]:
    """Things sent back to the site team with a comment, still to be corrected."""
    out = []
    marks = ",".join("?" * len(site_ids)) or "''"
    args = tuple(site_ids)
    for w in db.rows(ctx.conn, "SELECT id, number, site_id, last_remarks FROM lb_work_orders WHERE status='draft' AND last_remarks IS NOT NULL AND site_id IN (%s)" % marks, args):
        out.append({"kind": "Work order", "number": w["number"] or "Draft", "remarks": w["last_remarks"], "href": "#/labour/work-orders/" + w["id"]})
    for r in db.rows(ctx.conn, """SELECT w.id, w.number, r.revision_no, r.last_remarks FROM lb_wo_revisions r JOIN lb_work_orders w ON w.id=r.wo_id
                                  WHERE r.status='draft' AND r.last_remarks IS NOT NULL AND w.status='active' AND w.site_id IN (%s)""" % marks, args):
        out.append({"kind": "Work order revision", "number": "%s R%d" % (r["number"], r["revision_no"]), "remarks": r["last_remarks"], "href": "#/labour/work-orders/" + r["id"]})
    for p in db.rows(ctx.conn, "SELECT id, number, last_remarks FROM lb_payment_lists WHERE status='draft' AND last_remarks IS NOT NULL AND site_id IN (%s)" % marks, args):
        out.append({"kind": "Weekly payment list", "number": p["number"], "remarks": p["last_remarks"], "href": "#/labour/payments/" + p["id"]})
    for b in db.rows(ctx.conn, "SELECT id, number, last_remarks FROM lb_bills WHERE status='draft' AND last_remarks IS NOT NULL AND site_id IN (%s)" % marks, args):
        out.append({"kind": "RA bill", "number": b["number"], "remarks": b["last_remarks"], "href": "#/labour/bills/" + b["id"]})
    return out


def _watch(ctx: Ctx, site_ids: set, today: dt.date) -> list[dict]:
    """Active work orders expiring within 30 days (or already expired), and those with more than 90% of a piece rate item billed."""
    out = []
    marks = ",".join("?" * len(site_ids)) or "''"
    for w in db.rows(ctx.conn, """SELECT w.*, s.code, v.name vendor FROM lb_work_orders w JOIN sites s ON s.id=w.site_id JOIN lb_vendors v ON v.id=w.vendor_id
                                  WHERE w.status='active' AND w.site_id IN (%s) ORDER BY w.number""" % marks, tuple(site_ids)):
        rev = wo_mod._revision(ctx, w)
        why = []
        if rev["expiry_date"]:
            left = (dt.date.fromisoformat(rev["expiry_date"]) - today).days
            if left < 0:
                why.append("Expired on %s" % _nice(rev["expiry_date"]))
            elif left <= EXPIRY_WATCH_DAYS:
                why.append("Expires in %d day%s" % (left, "" if left == 1 else "s"))
        done = wo_revisions.billed(ctx, w["id"])
        for i in wo_mod._items(ctx, rev["id"]):
            if i["basis"] != ws.PRW or _d(i["quantity"]) <= 0:
                continue
            pct = done.get(wo_revisions._key(i), ZERO) * 100 / _d(i["quantity"])
            if pct > BILLED_WATCH_PCT:
                why.append("%s: %d%% of the quantity is billed" % (i["sub_head_name"], int(pct)))
        if why:
            out.append({"wo_id": w["id"], "number": w["number"], "vendor": w["vendor"], "project_code": w["code"], "expiry_date": rev["expiry_date"], "why": why,
                        "href": "#/labour/work-orders/" + w["id"]})
    return out


def _nice(day: str) -> str:
    from . import inputs
    return inputs.nice_date(day)


def _engineer(ctx: Ctx, a: scope.Access, today: dt.date) -> list[dict]:
    out = []
    for s in _active_sites(ctx, a, {sid for sid, role in a.project_roles.items() if role == scope.SITE_ENGINEER}):
        if team.project_status(s) != "active":
            continue
        d = att.my_day(ctx, s["id"], today.isoformat())
        orders = d.get("work_orders") or []
        out.append({"site_id": s["id"], "project_code": s["code"], "project_name": s["name"], "day": today.isoformat(), "vendors": len(orders),
                    "filled": len([w for w in orders if w.get("entry")]), "status_name": d.get("status_name"), "entry_due": d.get("entry_due"),
                    "href": "#/labour/entry/%s/%s" % (s["id"], today.isoformat())})
    return out


def _vendor_approvals(ctx: Ctx, site_ids: set) -> list[dict]:
    """Everything waiting for the Managing Partner's approval, grouped by vendor."""
    marks = ",".join("?" * len(site_ids)) or "''"
    args = tuple(site_ids)
    queries = (
        ("Weekly payment", "#/labour/payments/", """SELECT p.id ref, p.number, p.site_id, r.vendor_id, r.actual_amount amount FROM lb_payment_rows r JOIN lb_payment_lists p ON p.id=r.list_id
                                                    WHERE p.status='pm_approved' AND r.hold=0 AND r.actual_amount>0 AND p.site_id IN (%s)"""),
        ("RA bill", "#/labour/bills/", "SELECT id ref, number, site_id, vendor_id, NULL amount FROM lb_bills WHERE status='certified' AND site_id IN (%s)"),
        ("Ad hoc advance", None, "SELECT id ref, reference number, site_id, vendor_id, amount FROM lb_advances WHERE status='requested' AND site_id IN (%s)"),
        ("Security deposit release", None, "SELECT r.id ref, r.reference number, w.site_id, w.vendor_id, r.amount FROM lb_sd_releases r JOIN lb_work_orders w ON w.id=r.wo_id WHERE r.status='requested' AND w.site_id IN (%s)"),
        ("Work order", "#/labour/work-orders/", "SELECT id ref, number, site_id, vendor_id, NULL amount FROM lb_work_orders WHERE status='pending_approval' AND waiting_on='%s' AND site_id IN (%%s)" % ctx.id.replace("'", "")),
    )
    codes = {s["id"]: s["code"] for s in db.rows(ctx.conn, "SELECT id, code FROM sites WHERE company_id=?", (ctx.company_id,))}
    names = {v["id"]: v["name"] for v in db.rows(ctx.conn, "SELECT id, name FROM lb_vendors WHERE company_id=?", (ctx.company_id,))}
    out: dict = {}
    for kind, href, sql in queries:
        for r in db.rows(ctx.conn, sql % marks, args):
            g = out.setdefault(r["vendor_id"], {"vendor": names.get(r["vendor_id"], ""), "total": 0.0, "items": []})
            amount = float(r["amount"]) if r["amount"] is not None else None
            g["total"] += amount or 0.0
            g["items"].append({"kind": kind, "number": r["number"], "project_code": codes.get(r["site_id"], ""), "amount": amount,
                               "href": href + r["ref"] if href else ("#/labour/payments" if kind == "Ad hoc advance" else "#/labour/bills")})
    return sorted(out.values(), key=lambda g: g["vendor"].lower())


def _unpaid_by_age(ctx: Ctx, today: dt.date) -> dict:
    """What is approved and not yet paid, by how long it has waited, with the oldest items named."""
    names = {v["id"]: v["name"] for v in db.rows(ctx.conn, "SELECT id, name FROM lb_vendors WHERE company_id=?", (ctx.company_id,))}
    buckets = [{"label": "Up to 7 days", "upto": 7, "count": 0, "amount": 0.0}, {"label": "8 to 15 days", "upto": 15, "count": 0, "amount": 0.0},
               {"label": "16 to 30 days", "upto": 30, "count": 0, "amount": 0.0}, {"label": "More than 30 days", "upto": None, "count": 0, "amount": 0.0}]
    items = []
    for p in tally.payables(ctx):
        at = core.to_ist(p["approved_at"])
        age = (today - at.date()).days if at else 0
        b = next(x for x in buckets if x["upto"] is None or age <= x["upto"])
        b["count"] += 1
        b["amount"] += float(p["open"])
        items.append({"reference": p["reference"], "type_name": p["type_name"], "vendor": names.get(p["vendor_id"], ""), "wo_number": p["wo_number"], "amount": float(p["open"]),
                      "age_days": age, "part_paid": p["part_paid"], "href": p["href"]})
    items.sort(key=lambda x: -x["age_days"])
    return {"buckets": [{k: v for k, v in b.items() if k != "upto"} for b in buckets], "oldest": items[:8], "count": len(items)}


def _cancelled(ctx: Ctx) -> list[dict]:
    """Payments cancelled in the last 30 days, with the reason: the Managing Partner sees what Accounts decided not to pay."""
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
    out = []
    for r in db.rows(ctx.conn, """SELECT a.*, v.name vendor, w.number wo_number FROM lb_advances a JOIN lb_vendors v ON v.id=a.vendor_id JOIN lb_work_orders w ON w.id=a.wo_id
                                  WHERE a.company_id=? AND a.cancelled_at>=? ORDER BY a.cancelled_at DESC LIMIT 20""", (ctx.company_id, since)):
        paid = _d(r["paid_amount"]) if r["status"] == "paid" else ZERO
        who = ctx.members.get(r["cancelled_by"])
        out.append({"reference": r["reference"], "vendor": r["vendor"], "wo_number": r["wo_number"], "amount": float(_d(r["amount"]) - paid), "cancel_reason": r["cancel_reason"],
                    "cancelled_by_name": who.name if who else None, "cancelled_at": r["cancelled_at"],
                    "href": "#/labour/payments/" + r["list_id"] if r["list_id"] else "#/labour/work-orders/" + r["wo_id"]})
    return out


def summary(ctx: Ctx) -> dict:
    a = acc.load(ctx)
    today = core.today()
    out = {"today": today.isoformat(), "roles": [scope.ROLE_NAMES[r] for r in sorted(a.roles_on(None))], "waiting": inbox.waiting(ctx) if a.any else [],
           "partner": None, "site": None, "engineer": None, "accounts": None}
    if not a.any:
        return out
    if a.global_roles & {scope.MANAGING_PARTNER, scope.BACKUP_APPROVER, scope.VIEWER}:
        sites = _active_sites(ctx, a)
        adv = _advance_outstanding(ctx, sites)
        weeks = _week_payments(ctx, sites, today)
        out["partner"] = {"week_payments": weeks, "week_total": sum(w["list_total"] for w in weeks), "advances": adv,
                          "advance_outstanding": sum(x["advance_outstanding"] for x in adv), "missing_dlr": _missing(ctx, sites, today),
                          "payables_total": float(sum((p["open"] for p in tally.payables(ctx)), ZERO)),
                          "unpaid": _unpaid_by_age(ctx, today), "cancelled": _cancelled(ctx),
                          "vendor_approvals": _vendor_approvals(ctx, {s["id"] for s in sites}) if scope.MANAGING_PARTNER in a.global_roles else []}
    mine = {sid for sid, role in a.project_roles.items() if role in (scope.PM, scope.QS)}
    if mine:
        sites = _active_sites(ctx, a, mine)
        out["site"] = {"dlr_today": _dlr_today(ctx, sites, today), "returned": _returned(ctx, a, mine), "watch": _watch(ctx, mine, today),
                       "missing_dlr": _missing(ctx, sites, today)}
    if scope.SITE_ENGINEER in a.project_roles.values():
        out["engineer"] = _engineer(ctx, a, today)
    if scope.ACCOUNTS in a.global_roles:
        q = tally.payables(ctx)
        by_type: dict = {}
        for p in q:
            g = by_type.setdefault(p["type_name"], {"type_name": p["type_name"], "count": 0, "amount": ZERO})
            g["count"] += 1; g["amount"] += p["open"]
        oldest = min((p["approved_at"] for p in q if p["approved_at"]), default=None)
        at = core.to_ist(oldest)
        out["accounts"] = {"payables_count": len(q), "payables_total": float(sum((p["open"] for p in q), ZERO)),
                           "by_type": [dict(g, amount=float(g["amount"])) for g in by_type.values()], "oldest_days": (today - at.date()).days if at else None,
                           "review_count": tally._review_count(ctx), "last_import": tally.last_import(ctx)}
    return acc.shaped(a, out)
