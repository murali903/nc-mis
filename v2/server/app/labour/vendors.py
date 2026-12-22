"""Labour vendors (contractors). One record per vendor, shared by every project.

Who may do what (design document, section 5):
  * PM, QS and Accounts add vendors and edit the general fields.
  * Only Accounts edits PAN, GST, TDS, bank details, the Tally ledger name and the status.
  * A Site Engineer never creates or edits a vendor: he is given a short list to pick from.
  * Bank details are sent only to Accounts and the Managing Partner.
"""
from __future__ import annotations

import json

from .. import core, db
from ..core import Ctx, Forbidden, NotFound
from ..domain.model import RuleError
from . import access as acc
from . import inputs
from .rules import scope

STATUSES = {"incomplete": "Incomplete", "active": "Active", "blocked": "Blocked"}
GENERAL = ("name", "contact_person", "mobile", "address", "trades")
ACCOUNTS = ("pan", "gst_registered", "gstin", "gst_rate", "tds_rate", "bank_account_name", "bank_account_no",
            "bank_ifsc", "bank_name", "tally_ledger_name", "status")


def _vendor(ctx: Ctx, vendor_id: str) -> dict:
    v = db.row(ctx.conn, "SELECT * FROM lb_vendors WHERE id=? AND company_id=?", (vendor_id if isinstance(vendor_id, str) else "", ctx.company_id))
    if not v:
        raise NotFound("Vendor not found")
    return v


def _trade_names(ctx: Ctx) -> dict:
    return {r["id"]: r["name"] for r in db.rows(ctx.conn, "SELECT id, name FROM lb_work_head_names WHERE company_id=?", (ctx.company_id,))}


def _out(v: dict, names: dict) -> dict:
    trades = [t for t in core.json_list(v["trades"]) if t in names]
    num = lambda x: float(x) if x is not None else None
    return {"id": v["id"], "code": v["code"], "name": v["name"], "contact_person": v["contact_person"], "mobile": v["mobile"],
            "address": v["address"], "trades": trades, "trade_names": [names[t] for t in trades],
            "pan": v["pan"], "gst_registered": bool(v["gst_registered"]), "gstin": v["gstin"], "gst_rate": num(v["gst_rate"]),
            "tds_rate": num(v["tds_rate"]), "bank_account_name": v["bank_account_name"], "bank_account_no": v["bank_account_no"],
            "bank_ifsc": v["bank_ifsc"], "bank_name": v["bank_name"], "tally_ledger_name": v["tally_ledger_name"],
            "status": v["status"], "status_name": STATUSES[v["status"]], "missing": missing_for_active(v)}


def missing_for_active(v: dict) -> list[str]:
    """What Accounts still has to fill before this vendor can be Active."""
    out = []
    if not v["pan"]:
        out.append("PAN")
    if v["tds_rate"] is None:
        out.append("TDS rate")
    if not v["tally_ledger_name"]:
        out.append("Tally ledger name")
    if v["gst_registered"] and not v["gstin"]:
        out.append("GSTIN")
    if v["gst_registered"] and v["gst_rate"] is None:
        out.append("GST rate")
    return out


# ------------------------------------------------------------------ reading
def list_vendors(ctx: Ctx) -> dict:
    a = acc.load(ctx)
    acc.need(a, scope.VENDOR_VIEW, what="see labour vendors")
    names = _trade_names(ctx)
    rows = db.rows(ctx.conn, "SELECT * FROM lb_vendors WHERE company_id=? ORDER BY lower(name)", (ctx.company_id,))
    return acc.shaped(a, {"vendors": [_out(v, names) for v in rows], "trades": [[k, n] for k, n in sorted(names.items(), key=lambda x: x[1].lower())],
                          "statuses": [[k, n] for k, n in STATUSES.items()],
                          "can": {"add": a.can(scope.VENDOR_EDIT), "edit_general": a.can(scope.VENDOR_EDIT), "edit_accounts": a.can(scope.VENDOR_EDIT_ACCOUNTS)}})


def get_vendor(ctx: Ctx, vendor_id: str) -> dict:
    a = acc.load(ctx)
    acc.need(a, scope.VENDOR_VIEW, what="see labour vendors")
    out = _out(_vendor(ctx, vendor_id), _trade_names(ctx))
    from . import work_orders                       # imported here: work_orders imports this layer's neighbours
    mine = [w for w in work_orders.list_work_orders(ctx)["work_orders"] if w["vendor_id"] == out["id"]]          # only those this person may see
    out["work_orders"] = mine
    out["sites"] = sorted({(w["site_id"], w["project_code"]) for w in mine if w["status"] in ("active", "pending_approval", "closed")}, key=lambda x: x[1])
    out["sites"] = [{"site_id": s, "code": c} for s, c in out["sites"]]
    from . import payments
    out["payments"] = payments.vendor_payments(ctx, out["id"], lambda sid: a.sees_project(sid) and a.can(scope.PAY_VIEW, sid)) if a.can(scope.PAY_VIEW) else []
    return acc.shaped(a, out)


def pick_list(ctx: Ctx) -> list[dict]:
    """Vendors to choose from: code and name only, blocked ones left out. This is all a Site Engineer is given."""
    a = acc.load(ctx)
    if not (a.can(scope.VENDOR_PICK) or a.can(scope.VENDOR_VIEW)):
        raise Forbidden("Your role is not allowed to choose labour vendors")
    return [{"id": v["id"], "code": v["code"], "name": v["name"]} for v in
            db.rows(ctx.conn, "SELECT id, code, name FROM lb_vendors WHERE company_id=? AND status<>'blocked' ORDER BY lower(name)", (ctx.company_id,))]


# ------------------------------------------------------------------ writing
def _next_code(ctx: Ctx) -> str:
    key = "lb:vendor:" + ctx.company_id
    ctx.conn.execute("INSERT INTO counters(key, value) VALUES (?,0) ON CONFLICT(key) DO NOTHING", (key,))
    ctx.conn.execute("UPDATE counters SET value=value+1 WHERE key=?", (key,))
    return "LV-%04d" % ctx.conn.execute("SELECT value FROM counters WHERE key=?", (key,)).fetchone()[0]


def _general(ctx: Ctx, data: dict, cur: dict | None) -> dict:
    get = lambda k: data[k] if k in data else (cur[k] if cur else None)
    trades = data["trades"] if "trades" in data else (core.json_list(cur["trades"]) if cur else [])
    if trades in (None, ""):
        trades = []
    if not isinstance(trades, list) or not all(isinstance(t, str) for t in trades):
        raise RuleError("Choose the vendor's trades from the list")
    known = _trade_names(ctx)
    if any(t not in known for t in trades):
        raise RuleError("Choose the vendor's trades from the list")
    return {"name": inputs.text(get("name"), "Vendor name", 200, required=True),
            "contact_person": inputs.text(get("contact_person"), "Contact person", 120),
            "mobile": inputs.mobile(get("mobile")),
            "address": inputs.text(get("address"), "Address", 500),
            "trades": json.dumps(sorted(set(trades)))}


def create_vendor(ctx: Ctx, data: dict) -> dict:
    """Adds a vendor with its general details. It stays Incomplete until Accounts fills the tax and Tally fields."""
    a = acc.load(ctx)
    acc.need(a, scope.VENDOR_EDIT, what="add labour vendors")
    f = _general(ctx, data, None)
    dup = db.row(ctx.conn, "SELECT code FROM lb_vendors WHERE company_id=? AND lower(name)=lower(?) AND mobile=?", (ctx.company_id, f["name"], f["mobile"]))
    if dup:
        raise RuleError("This vendor is already in the list as %s" % dup["code"])
    vid, code, now = db.new_id(), _next_code(ctx), core.now()
    ctx.conn.execute("INSERT INTO lb_vendors(id, company_id, code, name, contact_person, mobile, address, trades, status, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,'incomplete',?,?,?)",
                     (vid, ctx.company_id, code, f["name"], f["contact_person"], f["mobile"], f["address"], f["trades"], ctx.id, now, now))
    core.emit(ctx, "labour.vendor.added", "lb_vendor", vid, ctx.id, ctx.company_id, code=code, name=f["name"])
    accounts = [r["member_id"] for r in db.rows(ctx.conn, "SELECT member_id FROM lb_global_roles WHERE company_id=? AND role=?", (ctx.company_id, scope.ACCOUNTS))]
    core.notify(ctx.conn, accounts, "New labour vendor %s (%s) needs its tax and Tally details" % (f["name"], code), "#/labour/vendors", skip=ctx.id)
    return get_vendor(ctx, vid)


def update_vendor(ctx: Ctx, vendor_id: str, data: dict) -> dict:
    """Changes a vendor. General fields need the general right; tax, bank, Tally and status fields need Accounts."""
    a = acc.load(ctx)
    cur = _vendor(ctx, vendor_id)
    wants_general = any(k in data for k in GENERAL)
    wants_accounts = any(k in data for k in ACCOUNTS)
    if wants_general:
        acc.need(a, scope.VENDOR_EDIT, what="change labour vendors")
    if wants_accounts:
        acc.need(a, scope.VENDOR_EDIT_ACCOUNTS, what="change a vendor's tax, bank or Tally details")
    if not (wants_general or wants_accounts):
        acc.need(a, scope.VENDOR_VIEW, what="see labour vendors")
        return get_vendor(ctx, cur["id"])
    new = dict(cur)
    if wants_general:
        new.update(_general(ctx, data, cur))
        dup = db.row(ctx.conn, "SELECT code FROM lb_vendors WHERE company_id=? AND lower(name)=lower(?) AND mobile=? AND id<>?", (ctx.company_id, new["name"], new["mobile"], cur["id"]))
        if dup:
            raise RuleError("A vendor with this name and mobile is already in the list as %s" % dup["code"])
    if wants_accounts:
        new.update(_accounts(ctx, data, cur))
    if new["status"] == "active" and missing_for_active(new):
        raise RuleError("To make this vendor Active, fill: %s" % ", ".join(missing_for_active(new)))
    cols = [k for k in GENERAL + ACCOUNTS if new[k] != cur[k]]
    if cols:
        ctx.conn.execute("UPDATE lb_vendors SET %s, updated_at=? WHERE id=?" % ", ".join(c + "=?" for c in cols),
                         tuple(_db(new[c]) for c in cols) + (core.now(), cur["id"]))
        hide = lambda k, v: "(changed)" if k in acc.BANK_KEYS and v else v            # account numbers are not copied into the log
        core.emit(ctx, "labour.vendor.changed", "lb_vendor", cur["id"], ctx.id, ctx.company_id, code=cur["code"],
                  old={k: hide(k, _plain(cur[k])) for k in cols}, new={k: hide(k, _plain(new[k])) for k in cols})
    return get_vendor(ctx, cur["id"])


def _plain(v):
    from decimal import Decimal
    return float(v) if isinstance(v, Decimal) else v


def _db(v):
    from decimal import Decimal
    return str(v) if isinstance(v, Decimal) else v


def _accounts(ctx: Ctx, data: dict, cur: dict) -> dict:
    get = lambda k: data[k] if k in data else cur[k]
    out = {"pan": inputs.pattern(get("pan"), inputs.PAN, "PAN", "ABCDE1234F"),
           "gst_registered": 1 if inputs.flag(get("gst_registered")) else 0,
           "gstin": inputs.pattern(get("gstin"), inputs.GSTIN, "GSTIN", "36ABCDE1234F1Z5"),
           "gst_rate": inputs.percent(get("gst_rate"), "GST rate"),
           "tds_rate": inputs.percent(get("tds_rate"), "TDS rate"),
           "bank_account_name": inputs.text(get("bank_account_name"), "Account holder name", 120),
           "bank_account_no": _account_no(get("bank_account_no")),
           "bank_ifsc": inputs.pattern(get("bank_ifsc"), inputs.IFSC, "IFSC", "HDFC0001234"),
           "bank_name": inputs.text(get("bank_name"), "Bank name", 120),
           "tally_ledger_name": inputs.text(get("tally_ledger_name"), "Tally ledger name", 200),
           "status": inputs.choice(get("status"), STATUSES, "status")}
    if not out["gst_registered"]:
        out["gstin"], out["gst_rate"] = None, None
    elif out["gstin"] and out["pan"] and out["gstin"][2:12] != out["pan"]:
        raise RuleError("The GSTIN does not contain this vendor's PAN")
    squash = lambda v: " ".join(str(v).split()).lower()            # Tally names are matched ignoring case and extra spaces
    for col, label, value in (("pan", "PAN", out["pan"]), ("gstin", "GSTIN", out["gstin"]), ("tally_ledger_name", "Tally ledger name", out["tally_ledger_name"])):
        if value:
            for other in db.rows(ctx.conn, "SELECT code, name, %s v FROM lb_vendors WHERE company_id=? AND %s IS NOT NULL AND id<>?" % (col, col), (ctx.company_id, cur["id"])):
                if squash(other["v"]) == squash(value):
                    raise RuleError("%s %s is already on vendor %s (%s)" % (label, value, other["name"], other["code"]))
    return out


def _account_no(v) -> str | None:
    raw = inputs.text(str(v) if isinstance(v, int) and not isinstance(v, bool) else v, "Account number", 30)
    if raw is None:
        return None
    raw = raw.replace(" ", "")
    if not raw.isdigit() or not 6 <= len(raw) <= 20:
        raise RuleError("Account number must be 6 to 20 digits")
    return raw
