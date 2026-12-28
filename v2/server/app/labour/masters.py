"""The masters a work order is built from: work head names (company-wide), work heads and sub-heads
(per project), labour categories (company-wide) and the module's company settings.

Vendors are in vendors.py.
"""
from __future__ import annotations

from decimal import Decimal

from .. import core, db
from ..core import Ctx, Forbidden, NotFound
from ..domain.model import RuleError
from . import access as acc
from . import inputs, sheets, team
from .rules import scope

UNITS = ("sq m", "cu m", "kg", "tonne", "running m", "number")
SKILL_LEVELS = {"skilled": "Skilled", "semi_skilled": "Semi-skilled", "unskilled": "Unskilled"}
MAX_UPLOAD_ROWS = 500

# Company settings: key -> (label, default, kind). Stored in the shared `settings` table as "labour.<key>".
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
SETTINGS = {
    "week_start": ("Payment week starts on", "friday", "weekday"),
    "working_days_per_week": ("Working days per week", "6", "days"),
    "dlr_entry_due": ("DLR entry due by (a WhatsApp reminder goes after this)", "10:00", "time"),
    "dlr_approval_due": ("DLR approval due by (next day)", "10:00", "time"),
    "backdate_days": ("Days back an unapproved day can still be entered", "2", "backdate"),
    "default_sd_pct": ("Default security deposit (%)", "5", "percent"),
    "billing_tolerance_pct": ("Billing tolerance over work order quantity (%)", "0", "percent"),
    "wo_expiry_warning_days": ("Warn this many days before a work order expires", "30", "warning"),
}


# ------------------------------------------------------------------ shared checks
def _may_edit_some_project(a: scope.Access) -> bool:
    """True for someone who maintains masters on at least one project."""
    return a.can(scope.MASTERS_EDIT)


def _open_project(ctx: Ctx, site_id: str) -> dict:
    """The project, refused when it is closed: a closed project is read-only."""
    site = db.row(ctx.conn, "SELECT * FROM sites WHERE id=? AND company_id=?", (site_id, ctx.company_id))
    if not site:
        raise NotFound("Project not found")
    if team.project_status(site) == "closed":
        raise RuleError("This project is closed, so nothing on it can be changed")
    return site


def _work_head(ctx: Ctx, work_head_id: str) -> dict:
    wh = db.row(ctx.conn, "SELECT w.*, n.name FROM lb_work_heads w JOIN lb_work_head_names n ON n.id=w.name_id WHERE w.id=? AND w.company_id=?",
                (work_head_id if isinstance(work_head_id, str) else "", ctx.company_id))
    if not wh:
        raise NotFound("Work head not found")
    return wh


def _sub_head_out(r: dict) -> dict:
    return {"id": r["id"], "work_head_id": r["work_head_id"], "name": r["name"], "unit": r["unit"],
            "boq_quantity": float(r["boq_quantity"]), "specification": r["specification"], "active": bool(r["active"])}


# ------------------------------------------------------------------ work head names (company-wide)
def work_head_names(ctx: Ctx) -> list[dict]:
    a = acc.load(ctx)
    if not (a.can(scope.MASTERS_VIEW) or a.can(scope.VENDOR_PICK)):
        raise Forbidden("Your role is not allowed to see work heads")
    return [{"id": r["id"], "name": r["name"], "active": bool(r["active"])} for r in
            db.rows(ctx.conn, "SELECT * FROM lb_work_head_names WHERE company_id=? ORDER BY lower(name)", (ctx.company_id,))]


def add_work_head_name(ctx: Ctx, data: dict) -> dict:
    """Adds a trade to the company-wide list, or returns the one already there under that name."""
    a = acc.load(ctx)
    if not (_may_edit_some_project(a) or a.can(scope.SETUP) or a.can(scope.VENDOR_EDIT)):          # a new trade can be typed while adding a vendor
        raise Forbidden("Your role is not allowed to add work head names")
    return _name_row(ctx, inputs.text(data.get("name"), "Work head name", 80, required=True))


def _name_row(ctx: Ctx, name: str) -> dict:
    have = db.row(ctx.conn, "SELECT * FROM lb_work_head_names WHERE company_id=? AND lower(name)=lower(?)", (ctx.company_id, name))
    if have:
        return {"id": have["id"], "name": have["name"], "active": bool(have["active"])}
    nid = db.new_id()
    ctx.conn.execute("INSERT INTO lb_work_head_names(id, company_id, name, active, created_by, created_at) VALUES (?,?,?,1,?,?)",
                     (nid, ctx.company_id, name, ctx.id, core.now()))
    core.emit(ctx, "labour.work_head_name.added", "lb_work_head_name", nid, ctx.id, ctx.company_id, name=name)
    return {"id": nid, "name": name, "active": True}


# ------------------------------------------------------------------ work heads (per project)
def work_heads(ctx: Ctx, site_id: str) -> dict:
    a = acc.load(ctx)
    acc.need(a, scope.MASTERS_VIEW, site_id, "see work heads")
    rows = db.rows(ctx.conn, """SELECT w.id, w.status, w.description, n.name,
                                       (SELECT COUNT(*) FROM lb_sub_heads s WHERE s.work_head_id=w.id AND s.active=1) sub_heads
                                FROM lb_work_heads w JOIN lb_work_head_names n ON n.id=w.name_id
                                WHERE w.site_id=? AND w.company_id=? ORDER BY lower(n.name)""", (site_id, ctx.company_id))
    return {"work_heads": rows, "can_edit": a.can(scope.MASTERS_EDIT, site_id)}


def add_work_head(ctx: Ctx, site_id: str, data: dict) -> dict:
    """Adds a work head to a project. The name comes from the company list; a new name is added to that list."""
    a = acc.load(ctx)
    acc.need(a, scope.MASTERS_EDIT, site_id, "add work heads")
    _open_project(ctx, site_id)
    if data.get("name_id"):
        name = db.row(ctx.conn, "SELECT * FROM lb_work_head_names WHERE id=? AND company_id=?", (inputs.ident(data.get("name_id"), "a work head name"), ctx.company_id))
        if not name:
            raise RuleError("Choose a work head name")
    else:
        name = _name_row(ctx, inputs.text(data.get("name"), "Work head name", 80, required=True))
    if db.row(ctx.conn, "SELECT 1 FROM lb_work_heads WHERE site_id=? AND name_id=?", (site_id, name["id"])):
        raise RuleError("This project already has a work head called %s" % name["name"])
    wid = db.new_id()
    now = core.now()
    ctx.conn.execute("INSERT INTO lb_work_heads(id, company_id, site_id, name_id, description, status, created_by, created_at, updated_at) VALUES (?,?,?,?,?,'active',?,?,?)",
                     (wid, ctx.company_id, site_id, name["id"], inputs.text(data.get("description"), "Description", 500), ctx.id, now, now))
    core.emit(ctx, "labour.work_head.added", "lb_work_head", wid, ctx.id, ctx.company_id, site_id=site_id, name=name["name"])
    return work_head(ctx, wid)


def update_work_head(ctx: Ctx, work_head_id: str, data: dict) -> dict:
    """Changes a work head's description or status. Its name and project never change."""
    wh = _work_head(ctx, work_head_id)
    a = acc.load(ctx)
    acc.need(a, scope.MASTERS_EDIT, wh["site_id"], "change work heads")
    _open_project(ctx, wh["site_id"])
    status = inputs.choice(data.get("status", wh["status"]), ("active", "closed"), "status")
    description = inputs.text(data.get("description"), "Description", 500) if "description" in data else wh["description"]
    ctx.conn.execute("UPDATE lb_work_heads SET description=?, status=?, updated_at=? WHERE id=?", (description, status, core.now(), wh["id"]))
    if (status, description) != (wh["status"], wh["description"]):
        core.emit(ctx, "labour.work_head.changed", "lb_work_head", wh["id"], ctx.id, ctx.company_id,
                  old={"status": wh["status"], "description": wh["description"]}, new={"status": status, "description": description})
    return work_head(ctx, wh["id"])


def work_head(ctx: Ctx, work_head_id: str) -> dict:
    wh = _work_head(ctx, work_head_id)
    a = acc.load(ctx)
    acc.need(a, scope.MASTERS_VIEW, wh["site_id"], "see this work head")
    site = db.row(ctx.conn, "SELECT * FROM sites WHERE id=?", (wh["site_id"],))
    subs = db.rows(ctx.conn, "SELECT * FROM lb_sub_heads WHERE work_head_id=? ORDER BY active DESC, lower(name)", (wh["id"],))
    return {"id": wh["id"], "name": wh["name"], "description": wh["description"], "status": wh["status"],
            "project": {"id": site["id"], "code": site["code"], "name": site["name"], "status": team.project_status(site)},
            "sub_heads": [_sub_head_out(s) for s in subs], "units": list(UNITS),
            "can_edit": a.can(scope.MASTERS_EDIT, wh["site_id"]) and team.project_status(site) != "closed"}


# ------------------------------------------------------------------ sub-heads
def _sub_head_fields(data: dict, row: int | None = None) -> dict:
    where = "Row %d: " % row if row else ""
    try:
        unit = data.get("unit")
        unit = unit.strip().lower() if isinstance(unit, str) else unit
        return {"name": inputs.text(data.get("name"), "Name", 200, required=True),
                "unit": inputs.choice(unit, UNITS, "unit (%s)" % ", ".join(UNITS)),
                "boq_quantity": inputs.quantity(data.get("boq_quantity"), "BOQ quantity"),
                "specification": inputs.text(data.get("specification"), "Specification", 1000)}
    except RuleError as e:
        raise RuleError(where + str(e))


def _editable_work_head(ctx: Ctx, work_head_id: str) -> dict:
    wh = _work_head(ctx, work_head_id)
    acc.need(acc.load(ctx), scope.MASTERS_EDIT, wh["site_id"], "change sub-heads")
    _open_project(ctx, wh["site_id"])
    return wh


def _insert_sub_head(ctx: Ctx, wh: dict, f: dict) -> str:
    sid = db.new_id()
    now = core.now()
    ctx.conn.execute("INSERT INTO lb_sub_heads(id, company_id, work_head_id, name, unit, boq_quantity, specification, active, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,1,?,?,?)",
                     (sid, ctx.company_id, wh["id"], f["name"], f["unit"], inputs.db_num(f["boq_quantity"]), f["specification"], ctx.id, now, now))
    return sid


def add_sub_head(ctx: Ctx, work_head_id: str, data: dict) -> dict:
    wh = _editable_work_head(ctx, work_head_id)
    f = _sub_head_fields(data)
    if db.row(ctx.conn, "SELECT 1 FROM lb_sub_heads WHERE work_head_id=? AND lower(name)=lower(?)", (wh["id"], f["name"])):
        raise RuleError("%s already has a sub-head called %s" % (wh["name"], f["name"]))
    sid = _insert_sub_head(ctx, wh, f)
    core.emit(ctx, "labour.sub_head.added", "lb_sub_head", sid, ctx.id, ctx.company_id, work_head=wh["name"], name=f["name"], unit=f["unit"], boq_quantity=float(f["boq_quantity"]))
    return work_head(ctx, wh["id"])


def update_sub_head(ctx: Ctx, sub_head_id: str, data: dict) -> dict:
    cur = db.row(ctx.conn, "SELECT * FROM lb_sub_heads WHERE id=? AND company_id=?", (sub_head_id if isinstance(sub_head_id, str) else "", ctx.company_id))
    if not cur:
        raise NotFound("Sub-head not found")
    wh = _editable_work_head(ctx, cur["work_head_id"])
    f = _sub_head_fields({k: data.get(k, cur[k]) for k in ("name", "unit", "boq_quantity", "specification")})
    active = inputs.flag(data["active"]) if "active" in data else bool(cur["active"])
    if f["unit"] != cur["unit"]:
        used = db.row(ctx.conn, """SELECT w.number FROM lb_wo_items i JOIN lb_wo_revisions r ON r.id=i.revision_id JOIN lb_work_orders w ON w.id=r.wo_id
                                   WHERE i.sub_head_id=? AND w.number IS NOT NULL LIMIT 1""", (cur["id"],))
        if used:
            raise RuleError("The unit cannot change: this sub-head is already on work order %s. Add a new sub-head instead." % used["number"])
    if db.row(ctx.conn, "SELECT 1 FROM lb_sub_heads WHERE work_head_id=? AND lower(name)=lower(?) AND id<>?", (wh["id"], f["name"], cur["id"])):
        raise RuleError("%s already has a sub-head called %s" % (wh["name"], f["name"]))
    ctx.conn.execute("UPDATE lb_sub_heads SET name=?, unit=?, boq_quantity=?, specification=?, active=?, updated_at=? WHERE id=?",
                     (f["name"], f["unit"], inputs.db_num(f["boq_quantity"]), f["specification"], 1 if active else 0, core.now(), cur["id"]))
    old = {"name": cur["name"], "unit": cur["unit"], "boq_quantity": float(cur["boq_quantity"]), "specification": cur["specification"], "active": bool(cur["active"])}
    new = {"name": f["name"], "unit": f["unit"], "boq_quantity": float(f["boq_quantity"]), "specification": f["specification"], "active": active}
    if old != new:
        core.emit(ctx, "labour.sub_head.changed", "lb_sub_head", cur["id"], ctx.id, ctx.company_id, old=old, new=new)
    return work_head(ctx, wh["id"])


def upload_sub_heads(ctx: Ctx, work_head_id: str, filename: str, blob: bytes) -> dict:
    """Adds sub-heads from an Excel or CSV sheet (name, unit, BOQ quantity, specification).

    All or nothing: if any row is wrong, nothing is added and every problem is listed."""
    wh = _editable_work_head(ctx, work_head_id)
    rows = sheets.read_table(filename, blob, required=("name", "unit", "boq quantity"), optional=("specification",), max_rows=MAX_UPLOAD_ROWS)
    have = {r["name"].lower() for r in db.rows(ctx.conn, "SELECT name FROM lb_sub_heads WHERE work_head_id=?", (wh["id"],))}
    problems, fields, seen = [], [], set()
    for n, r in rows:
        try:
            as_text = lambda v: None if v is None else str(v)       # a name typed as a number in the sheet is still a name
            f = _sub_head_fields({"name": as_text(r["name"]), "unit": as_text(r["unit"]), "boq_quantity": r["boq quantity"],
                                  "specification": as_text(r.get("specification"))}, n)
        except RuleError as e:
            problems.append(str(e))
            continue
        key = f["name"].lower()
        if key in have:
            problems.append("Row %d: %s already has a sub-head called %s" % (n, wh["name"], f["name"]))
        elif key in seen:
            problems.append("Row %d: %s appears more than once in the sheet" % (n, f["name"]))
        seen.add(key)
        fields.append(f)
    if not rows:
        problems.append("The sheet has no rows under its headings")
    if problems:
        raise RuleError("Nothing was added. " + " ".join(p if p.endswith(".") else p + "." for p in problems[:20])
                        + (" And %d more." % (len(problems) - 20) if len(problems) > 20 else ""))
    for f in fields:
        _insert_sub_head(ctx, wh, f)
    core.emit(ctx, "labour.sub_heads.uploaded", "lb_work_head", wh["id"], ctx.id, ctx.company_id, work_head=wh["name"], file=str(filename)[:120], count=len(fields))
    out = work_head(ctx, wh["id"])
    out["added"] = len(fields)
    return out


# ------------------------------------------------------------------ labour categories (company-wide)
def labour_categories(ctx: Ctx) -> dict:
    a = acc.load(ctx)
    if not a.any:
        raise Forbidden("You have no role in the labour module. Ask the administrator.")
    rows = db.rows(ctx.conn, "SELECT * FROM lb_labour_categories WHERE company_id=? ORDER BY active DESC, sort_order, lower(name)", (ctx.company_id,))
    return {"categories": [{"id": r["id"], "name": r["name"], "skill_level": r["skill_level"], "skill_level_name": SKILL_LEVELS[r["skill_level"]],
                            "active": bool(r["active"])} for r in rows],
            "skill_levels": [[k, v] for k, v in SKILL_LEVELS.items()], "can_edit": a.can(scope.SETUP)}


def save_labour_category(ctx: Ctx, data: dict, category_id: str | None = None) -> dict:
    """Adds a labour category or changes one. Categories are never deleted; one no longer used is made inactive."""
    acc.need(acc.load(ctx), scope.SETUP, what="change labour categories")
    cur = None
    if category_id is not None:
        cur = db.row(ctx.conn, "SELECT * FROM lb_labour_categories WHERE id=? AND company_id=?", (category_id if isinstance(category_id, str) else "", ctx.company_id))
        if not cur:
            raise NotFound("Labour category not found")
    name = inputs.text(data.get("name", cur["name"] if cur else None), "Name", 80, required=True)
    skill = inputs.choice(data.get("skill_level", cur["skill_level"] if cur else None), SKILL_LEVELS, "skill level")
    active = inputs.flag(data["active"]) if "active" in data else (bool(cur["active"]) if cur else True)
    if cur and cur["active"] and not active:
        used = db.rows(ctx.conn, """SELECT DISTINCT w.number FROM lb_wo_items i JOIN lb_work_orders w ON w.current_revision_id=i.revision_id
                                    WHERE i.labour_category_id=? AND w.status IN ('active', 'pending_approval') ORDER BY w.number""", (cur["id"],))
        if used:
            raise RuleError("%s is on work order%s %s, so it cannot be taken out of use yet" % (cur["name"], "" if len(used) == 1 else "s", ", ".join(u["number"] or "draft" for u in used[:5])))
    if db.row(ctx.conn, "SELECT 1 FROM lb_labour_categories WHERE company_id=? AND lower(name)=lower(?) AND id<>?", (ctx.company_id, name, cur["id"] if cur else "")):
        raise RuleError("There is already a labour category called %s" % name)
    if cur:
        ctx.conn.execute("UPDATE lb_labour_categories SET name=?, skill_level=?, active=? WHERE id=?", (name, skill, 1 if active else 0, cur["id"]))
        old = {"name": cur["name"], "skill_level": cur["skill_level"], "active": bool(cur["active"])}
        new = {"name": name, "skill_level": skill, "active": active}
        if old != new:
            core.emit(ctx, "labour.category.changed", "lb_labour_category", cur["id"], ctx.id, ctx.company_id, old=old, new=new)
    else:
        cid = db.new_id()
        top = db.row(ctx.conn, "SELECT COALESCE(MAX(sort_order), 0) m FROM lb_labour_categories WHERE company_id=?", (ctx.company_id,))["m"]
        ctx.conn.execute("INSERT INTO lb_labour_categories(id, company_id, name, skill_level, active, sort_order) VALUES (?,?,?,?,1,?)",
                         (cid, ctx.company_id, name, skill, int(top) + 10))
        core.emit(ctx, "labour.category.added", "lb_labour_category", cid, ctx.id, ctx.company_id, name=name, skill_level=skill)
    return labour_categories(ctx)


# ------------------------------------------------------------------ company settings
def setting(ctx_or_conn, company_id: str, key: str) -> str:
    """One labour setting as text, or its default."""
    conn = getattr(ctx_or_conn, "conn", ctx_or_conn)
    return core.setting(conn, company_id, "labour." + key, SETTINGS[key][1])


def settings(ctx: Ctx) -> dict:
    a = acc.load(ctx)
    if not a.any:
        raise Forbidden("You have no role in the labour module. Ask the administrator.")
    money = a.sees_money()            # a Site Engineer is not sent the security deposit or billing tolerance
    return {"settings": [{"key": k, "label": label, "value": setting(ctx, ctx.company_id, k), "default": default, "kind": kind}
                         for k, (label, default, kind) in SETTINGS.items() if money or kind != "percent"],
            "weekdays": list(WEEKDAYS), "can_edit": a.can(scope.SETUP)}


def _setting_value(key: str, v) -> str:
    label, _, kind = SETTINGS[key]
    if kind == "weekday":
        return inputs.choice(v.strip().lower() if isinstance(v, str) else v, WEEKDAYS, "day of the week")
    if kind == "days":
        return str(inputs.whole(v, label, 1, 7))
    if kind == "backdate":
        return str(inputs.whole(v, label, 0, 31))
    if kind == "warning":
        return str(inputs.whole(v, label, 0, 365))
    if kind == "percent":
        p = inputs.percent(v, label)
        if p is None:
            raise RuleError("%s is required" % label)
        return str(p.normalize()) if p == p.to_integral_value() else str(p)
    if kind == "time":
        if not isinstance(v, str) or not _is_time(v.strip()):
            raise RuleError("%s must be a time such as 10:00" % label)
        return v.strip()
    raise RuleError("Unknown setting")


def _is_time(s: str) -> bool:
    parts = s.split(":")
    return s.isascii() and len(parts) == 2 and all(p.isdigit() and len(p) == 2 for p in parts) and int(parts[0]) < 24 and int(parts[1]) < 60


def update_settings(ctx: Ctx, data: dict) -> dict:
    """Changes one or more settings. Unknown keys are refused; nothing is saved unless every value is valid."""
    acc.need(acc.load(ctx), scope.SETUP, what="change labour settings")
    unknown = [k for k in data if k not in SETTINGS]
    if unknown:
        raise RuleError("Unknown setting: %s" % ", ".join(str(k)[:40] for k in unknown[:5]))
    new = {k: _setting_value(k, v) for k, v in data.items()}
    for k, v in new.items():
        old = setting(ctx, ctx.company_id, k)
        if v == old:
            continue
        ctx.conn.execute("DELETE FROM settings WHERE company_id=? AND key=?", (ctx.company_id, "labour." + k))
        ctx.conn.execute("INSERT INTO settings(company_id, key, value) VALUES (?,?,?)", (ctx.company_id, "labour." + k, v))
        core.emit(ctx, "labour.setting.changed", "lb_setting", k, ctx.id, ctx.company_id, old=old, new=v)
    return settings(ctx)
