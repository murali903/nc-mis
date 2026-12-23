"""Setting the module up for a project: the labour fields of the project, its team, head-office
roles and work order limits. Admin only, except reading.

The project is the shared `sites` row; this module writes only the four labour columns on it.
"""
from __future__ import annotations

from decimal import Decimal

from .. import core, db
from ..core import Ctx, NotFound
from ..domain.model import RuleError
from . import access as acc
from . import inputs
from .rules import scope

PROJECT_STATUSES = ("active", "on_hold", "closed")
STATUS_NAMES = {"active": "Active", "on_hold": "On hold", "closed": "Closed"}


def project_status(site: dict) -> str:
    """The labour status of a project. Until one is set it follows the site's own active flag."""
    return site.get("project_status") or ("active" if site["active"] else "closed")


def _site(ctx: Ctx, site_id: str) -> dict:
    s = db.row(ctx.conn, "SELECT * FROM sites WHERE id=? AND company_id=?", (site_id if isinstance(site_id, str) else "", ctx.company_id))
    if not s:
        raise NotFound("Project not found")
    return s


def _project(ctx: Ctx, site: dict, team: list[dict] | None = None) -> dict:
    out = {"id": site["id"], "code": site["code"], "name": site["name"], "location": site["location"],
           "client": site.get("client"), "start_date": site.get("start_date"),
           "tally_cost_centre": site.get("tally_cost_centre"), "status": project_status(site),
           "status_name": STATUS_NAMES[project_status(site)]}
    if team is not None:
        out["team"] = team
    return out


def _team(ctx: Ctx, site_id: str) -> list[dict]:
    rows = db.rows(ctx.conn, "SELECT member_id, role FROM lb_project_members WHERE site_id=? AND active=1", (site_id,))
    out = []
    for r in rows:
        m = ctx.members.get(r["member_id"])
        if m and m.active:
            boss = ctx.members.get(m.reports_to) if m.reports_to else None
            out.append({"member_id": m.id, "name": m.name, "role": r["role"], "role_name": scope.ROLE_NAMES[r["role"]],
                        "reports_to_name": boss.name if boss else None})
    order = {role: i for i, role in enumerate(scope.PROJECT_ROLES)}
    return sorted(out, key=lambda x: (order[x["role"]], x["name"].lower()))


# ------------------------------------------------------------------ reading
def status(ctx: Ctx) -> dict:
    """What the screens need at sign-in: is the module here, and what is this person in it."""
    from . import schema
    if not schema.installed(ctx.conn):
        return {"installed": False, "pending_migrations": schema.pending(ctx.conn)}
    from . import dlr, work_orders                  # imported here: they import this module
    a = acc.load(ctx)
    waiting = work_orders.waiting_count(ctx)
    dlr_waiting = dlr.waiting_count(ctx)
    sites = {s["id"]: s for s in db.rows(ctx.conn, "SELECT id, code, name FROM sites WHERE company_id=?", (ctx.company_id,))}
    return {
        # someone up the reporting line with a work order waiting on them is in the module too, role or not
        "installed": True, "member": a.any or waiting > 0 or dlr_waiting > 0, "admin": a.is_admin, "waiting": waiting, "dlr_waiting": dlr_waiting,
        "global_roles": sorted(a.global_roles),
        "projects": [{"site_id": sid, "code": sites[sid]["code"], "name": sites[sid]["name"], "role": role,
                      "role_name": scope.ROLE_NAMES[role]} for sid, role in a.project_roles.items() if sid in sites],
        "can": {"setup": a.can(scope.SETUP), "see_projects": a.can(scope.PROJECT_VIEW), "see_vendors": a.can(scope.VENDOR_VIEW),
                "see_masters": a.can(scope.MASTERS_VIEW), "enter": a.can(scope.ENTRY_ENTER), "board": a.can(scope.DLR_VIEW), "pay": a.can(scope.PAY_VIEW),
                "tally": a.can(scope.TALLY_VIEW)},
        "today": core.today().isoformat(),
    }


def list_projects(ctx: Ctx) -> list[dict]:
    a = acc.load(ctx)
    acc.need(a, scope.PROJECT_VIEW, what="see labour projects")
    sites = db.rows(ctx.conn, "SELECT * FROM sites WHERE company_id=? ORDER BY name", (ctx.company_id,))
    counts: dict[str, dict] = {}
    for r in db.rows(ctx.conn, "SELECT site_id, role, COUNT(*) n FROM lb_project_members WHERE active=1 GROUP BY site_id, role"):
        counts.setdefault(r["site_id"], {})[r["role"]] = r["n"]
    out = []
    for s in sites:
        if a.sees_project(s["id"]):
            p = _project(ctx, s)
            p["team_counts"] = counts.get(s["id"], {})
            out.append(p)
    return out


def get_project(ctx: Ctx, site_id: str) -> dict:
    a = acc.load(ctx)
    acc.need(a, scope.PROJECT_VIEW, site_id, "see this project")
    out = _project(ctx, _site(ctx, site_id), _team(ctx, site_id))
    from . import work_orders                       # imported here: work_orders imports this module
    out["work_orders"] = [w for w in work_orders.list_work_orders(ctx)["work_orders"] if w["site_id"] == out["id"]]
    return out


def people(ctx: Ctx) -> dict:
    """Everyone who could be given a labour role, with what they hold now. Admin only."""
    a = acc.load(ctx)
    acc.need(a, scope.SETUP, what="manage the labour team")
    globals_: dict[str, list] = {}
    for r in db.rows(ctx.conn, "SELECT member_id, role FROM lb_global_roles WHERE company_id=?", (ctx.company_id,)):
        globals_.setdefault(r["member_id"], []).append(r["role"])
    limits = {r["member_id"]: r for r in db.rows(ctx.conn, "SELECT * FROM lb_member_limits WHERE company_id=?", (ctx.company_id,))}
    out = []
    for m in sorted(ctx.members.values(), key=lambda x: x.name.lower()):
        if not m.active:
            continue
        lim = limits.get(m.id)
        boss = ctx.members.get(m.reports_to) if m.reports_to else None
        out.append({"member_id": m.id, "name": m.name, "mis_role": m.role, "reports_to_name": boss.name if boss else None,
                    "global_roles": sorted(globals_.get(m.id, [])),
                    "wo_limit": float(lim["wo_limit"]) if lim and lim["wo_limit"] is not None else None,
                    "wo_unlimited": bool(lim["wo_unlimited"]) if lim else False})
    return {"people": out, "project_roles": [[r, scope.ROLE_NAMES[r]] for r in scope.PROJECT_ROLES],
            "global_roles": [[r, scope.ROLE_NAMES[r]] for r in scope.GLOBAL_ROLES]}


# ------------------------------------------------------------------ writing (Admin)
def _setup(ctx: Ctx):
    a = acc.load(ctx)
    acc.need(a, scope.SETUP, what="set up the labour module")
    return a


def _active_member(ctx: Ctx, member_id: str):
    m = ctx.members.get(member_id) if isinstance(member_id, str) else None
    if m is None:
        raise RuleError("Choose a person")
    if not m.active:
        raise RuleError("%s is not an active user" % m.name)
    return m


def update_project(ctx: Ctx, site_id: str, data: dict) -> dict:
    """Sets the labour fields of a project. Nothing else on the site is touched."""
    _setup(ctx)
    site = _site(ctx, site_id)
    keep = lambda k: data[k] if k in data else site.get(k)           # a field that is not sent is left as it is
    new = {"client": inputs.text(keep("client"), "Client"),
           "start_date": inputs.date(keep("start_date"), "Start date"),
           "tally_cost_centre": inputs.text(keep("tally_cost_centre"), "Tally cost centre"),
           "project_status": data.get("status") or project_status(site)}
    if not isinstance(new["project_status"], str) or new["project_status"] not in PROJECT_STATUSES:
        raise RuleError("Choose a status: Active, On hold or Closed")
    old = {"client": site.get("client"), "start_date": site.get("start_date"),
           "tally_cost_centre": site.get("tally_cost_centre"), "project_status": site.get("project_status")}
    ctx.conn.execute("UPDATE sites SET client=?, start_date=?, tally_cost_centre=?, project_status=? WHERE id=?",
                     (new["client"], new["start_date"], new["tally_cost_centre"], new["project_status"], site_id))
    core.emit(ctx, "labour.project.updated", "lb_project", site_id, ctx.id, ctx.company_id, old=old, new=new)
    return get_project(ctx, site_id)


def set_team_member(ctx: Ctx, site_id: str, data: dict) -> dict:
    """Gives a person a labour role on a project, changes it, or (role empty) takes them off the project."""
    _setup(ctx)
    _site(ctx, site_id)
    m = _active_member(ctx, data.get("member_id"))
    role = data.get("role") or None
    if role is not None and (not isinstance(role, str) or role not in scope.PROJECT_ROLES):
        raise RuleError("Choose a role: Project Manager, QS or Site Engineer")
    cur = db.row(ctx.conn, "SELECT * FROM lb_project_members WHERE site_id=? AND member_id=?", (site_id, m.id))
    old = cur["role"] if cur and cur["active"] else None
    now = core.now()
    if role is None:
        if cur:
            ctx.conn.execute("UPDATE lb_project_members SET active=0, updated_at=? WHERE id=?", (now, cur["id"]))
    elif cur:
        ctx.conn.execute("UPDATE lb_project_members SET role=?, active=1, updated_at=? WHERE id=?", (role, now, cur["id"]))
    else:
        ctx.conn.execute("INSERT INTO lb_project_members(id, company_id, site_id, member_id, role, active, created_by, created_at, updated_at) VALUES (?,?,?,?,?,1,?,?,?)",
                         (db.new_id(), ctx.company_id, site_id, m.id, role, ctx.id, now, now))
    if old == scope.SITE_ENGINEER and role != scope.SITE_ENGINEER:
        # no longer a site engineer here: his work orders go back to "unassigned" instead of waiting on someone who cannot enter
        ctx.conn.execute("""UPDATE lb_wo_engineers SET removed_at=? WHERE member_id=? AND removed_at IS NULL
                            AND wo_id IN (SELECT id FROM lb_work_orders WHERE site_id=?)""", (now, m.id, site_id))
    if old != role:
        core.emit(ctx, "labour.team.changed", "lb_project", site_id, ctx.id, ctx.company_id, member=m.id, name=m.name, old=old, new=role)
    return get_project(ctx, site_id)


def set_global_role(ctx: Ctx, data: dict) -> dict:
    """Gives or takes away one head-office role."""
    _setup(ctx)
    m = _active_member(ctx, data.get("member_id"))
    role = data.get("role")
    if not isinstance(role, str) or role not in scope.GLOBAL_ROLES:
        raise RuleError("Choose a head-office role")
    on = inputs.flag(data.get("on"))
    has = db.row(ctx.conn, "SELECT id FROM lb_global_roles WHERE member_id=? AND role=?", (m.id, role))
    if on and not has:
        ctx.conn.execute("INSERT INTO lb_global_roles(id, company_id, member_id, role, created_by, created_at) VALUES (?,?,?,?,?,?)",
                         (db.new_id(), ctx.company_id, m.id, role, ctx.id, core.now()))
    elif not on and has:
        ctx.conn.execute("DELETE FROM lb_global_roles WHERE id=?", (has["id"],))
    if on != bool(has):
        core.emit(ctx, "labour.global_role.changed", "member", m.id, ctx.id, ctx.company_id, name=m.name, role=role, on=on)
    return people(ctx)


def set_limit(ctx: Ctx, data: dict) -> dict:
    """Sets how large a work order a person may approve or issue on their own. Empty = none."""
    _setup(ctx)
    m = _active_member(ctx, data.get("member_id"))
    unlimited = inputs.flag(data.get("wo_unlimited"))
    raw = data.get("wo_limit")
    limit = None
    if not unlimited and raw not in (None, ""):
        limit = inputs.money(raw, "Work order limit")
    cur = db.row(ctx.conn, "SELECT * FROM lb_member_limits WHERE member_id=?", (m.id,))
    old = {"wo_limit": float(cur["wo_limit"]) if cur and cur["wo_limit"] is not None else None, "wo_unlimited": bool(cur["wo_unlimited"]) if cur else False}
    new = {"wo_limit": float(limit) if limit is not None else None, "wo_unlimited": unlimited}
    stored = inputs.db_num(limit)
    if cur:
        ctx.conn.execute("UPDATE lb_member_limits SET wo_limit=?, wo_unlimited=?, updated_by=?, updated_at=? WHERE member_id=?",
                         (stored, 1 if unlimited else 0, ctx.id, core.now(), m.id))
    else:
        ctx.conn.execute("INSERT INTO lb_member_limits(member_id, company_id, wo_limit, wo_unlimited, updated_by, updated_at) VALUES (?,?,?,?,?,?)",
                         (m.id, ctx.company_id, stored, 1 if unlimited else 0, ctx.id, core.now()))
    if old != new:
        core.emit(ctx, "labour.limit.changed", "member", m.id, ctx.id, ctx.company_id, name=m.name, old=old, new=new)
    return people(ctx)


def wo_limit_of(ctx: Ctx, member_id: str) -> Decimal | None:
    """A person's work order authority: a rupee ceiling, Decimal('Infinity') for no ceiling, or None for none at all."""
    r = db.row(ctx.conn, "SELECT wo_limit, wo_unlimited FROM lb_member_limits WHERE member_id=?", (member_id,))
    if not r:
        return None
    if r["wo_unlimited"]:
        return Decimal("Infinity")
    return Decimal(str(r["wo_limit"])) if r["wo_limit"] is not None else None
