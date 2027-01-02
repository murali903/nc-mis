"""What is waiting on the signed-in person in the labour module, in one list: work orders to approve,
daily labour reports to confirm and revisions to decide. The dashboard and "My approvals" of the main
application show these rows next to indents and purchase orders.
"""
from __future__ import annotations

from .. import db
from ..core import Ctx
from . import access as acc
from . import bills, dlr, payments, tally, wo_revisions
from .rules import wo_state as ws


def waiting(ctx: Ctx) -> list[dict]:
    """One row per thing to decide: kind, number, what, who it came from, value (work orders only) and where to open it."""
    acc.require_installed(ctx.conn)
    out = []
    for w in db.rows(ctx.conn, """SELECT w.id, w.number, w.submitted_by, s.code, v.name vendor, r.value FROM lb_work_orders w JOIN sites s ON s.id=w.site_id
                                  JOIN lb_vendors v ON v.id=w.vendor_id JOIN lb_wo_revisions r ON r.wo_id=w.id AND r.status='pending_approval'
                                  WHERE w.company_id=? AND w.waiting_on=? AND w.status=? ORDER BY w.submitted_at""", (ctx.company_id, ctx.id, ws.PENDING)):
        who = ctx.members.get(w["submitted_by"])
        out.append({"kind": "Labour work order", "number": w["number"], "what": "%s, %s" % (w["vendor"], w["code"]), "who": who.name if who else "",
                    "value": float(w["value"]), "href": "#/labour/work-orders/" + w["id"]})
    d = dlr.waiting(ctx)
    for x in d["days"]:
        out.append({"kind": "Daily labour report", "number": "%s %s" % (x["code"], x["day"]), "what": "%d entr%s to confirm" % (x["entries"], "y" if x["entries"] == 1 else "ies"),
                    "who": "", "value": None, "href": "#/labour/dlr/%s/%s" % (x["site_id"], x["day"])})
    for x in d["revisions"]:
        out.append({"kind": "Labour report revision", "number": "%s %s R%d" % (x["code"], x["day"], x["revision_no"]), "what": x["reason"], "who": x["entered_by_name"] or "",
                    "value": None, "href": "#/labour/dlr/%s/%s" % (x["site_id"], x["day"])})
    return out + wo_revisions.waiting(ctx) + payments.waiting(ctx) + bills.waiting(ctx) + tally.waiting(ctx)
