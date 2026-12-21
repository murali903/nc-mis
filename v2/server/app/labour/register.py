"""The DLR register: "what is the DLR for this day, and is it approved?" for any project and date.

  calendar       one project, one month: each day's status and headcount
  all_projects   one date: a line per project
  missing        past dates with no entry or no confirmation (the "Missing DLR" flag)
  monthly_xlsx   the monthly attendance register per vendor, as Excel (days down, categories across)

Open to the Managing Partner, PM, QS, Accounts and Viewer (action DLR_VIEW). Headcounts only: there
is no money anywhere in the register.
"""
from __future__ import annotations

import calendar as cal
import datetime as dt
import io

from .. import core, db
from ..core import Ctx
from ..domain.model import RuleError
from . import access as acc
from . import attendance as att
from . import dlr, team
from .rules import dlr_state as ds
from .rules import mandays, scope

MISSING_DAYS_BACK = 14


def parse_month(value) -> tuple[dt.date, dt.date]:
    """'2026-12' -> (first day, last day)."""
    try:
        if not isinstance(value, str) or len(value) != 7:
            raise ValueError
        y, m = int(value[:4]), int(value[5:])
        first = dt.date(y, m, 1)
        if value[4] != "-" or not 2000 <= y <= 2100:
            raise ValueError
    except (ValueError, TypeError):
        raise RuleError("Choose a month")
    return first, dt.date(y, m, cal.monthrange(y, m)[1])


def _figures(ctx: Ctx, site_id: str, first: dt.date, last: dt.date) -> dict[str, dict]:
    """Man-days and headcount per day of a project, in one query."""
    out: dict[str, dict] = {}
    for r in db.rows(ctx.conn, """SELECT d.day, l.prw_full, l.prw_half, l.nmr_full, l.nmr_half, l.nmr_ot_hours FROM lb_attendance_days d
                                  JOIN lb_attendance_entries e ON e.day_id=d.id JOIN lb_attendance_lines l ON l.entry_id=e.id
                                  WHERE d.site_id=? AND d.day>=? AND d.day<=?""", (site_id, first.isoformat(), last.isoformat())):
        out.setdefault(r["day"], []).append(r)
    return {day: mandays.totals(lines) for day, lines in out.items()}


def _day_states(ctx: Ctx, site_id: str, first: dt.date, last: dt.date) -> dict[str, dict]:
    rows = {r["day"]: r for r in db.rows(ctx.conn, "SELECT * FROM lb_attendance_days WHERE site_id=? AND day>=? AND day<=?", (site_id, first.isoformat(), last.isoformat()))}
    entered = {r["day"] for r in db.rows(ctx.conn, """SELECT DISTINCT d.day FROM lb_attendance_days d JOIN lb_attendance_entries e ON e.day_id=d.id
                                                      WHERE d.site_id=? AND d.day>=? AND d.day<=?""", (site_id, first.isoformat(), last.isoformat()))}
    pending = {r["day"] for r in db.rows(ctx.conn, """SELECT DISTINCT d.day FROM lb_attendance_days d JOIN lb_attendance_revisions r ON r.day_id=d.id
                                                      WHERE d.site_id=? AND r.status='pending' AND d.day>=? AND d.day<=?""", (site_id, first.isoformat(), last.isoformat()))}
    out = {}
    for day, r in rows.items():
        shown = ds.shown_status(r["status"], day in entered, day in pending)
        out[day] = {"status": r["status"], "shown_status": shown, "status_name": ds.status_name(shown, r["revision_no"]), "revision_no": r["revision_no"],
                    "approved_at": r["approved_at"], "no_work_reason_name": ds.NO_WORK_REASONS.get(r["no_work_reason"]) if r["no_work_reason"] else None}
    return out


def calendar(ctx: Ctx, site_id, month) -> dict:
    a = acc.load(ctx)
    site = att._site(ctx, site_id)
    acc.need(a, scope.DLR_VIEW, site["id"], "see the DLR register")
    first, last = parse_month(month)
    states, figs, today = _day_states(ctx, site["id"], first, last), _figures(ctx, site["id"], first, last), core.today()
    days = []
    for n in range((last - first).days + 1):
        d = first + dt.timedelta(days=n)
        s = states.get(d.isoformat()) or {"status": None, "shown_status": ds.NOT_ENTERED, "status_name": ds.STATUS_NAMES[ds.NOT_ENTERED], "revision_no": 0, "approved_at": None, "no_work_reason_name": None}
        f = figs.get(d.isoformat())
        days.append(dict(s, day=d.isoformat(), weekday=d.weekday(), future=d > today, man_days=float(f["total"]) if f else 0.0, headcount=f["headcount"] if f else 0))
    return {"project": {"id": site["id"], "code": site["code"], "name": site["name"]}, "month": first.isoformat()[:7], "today": today.isoformat(), "days": days}


def _sites(ctx: Ctx, a: scope.Access) -> list[dict]:
    """Projects whose DLR this person may see, that are not closed and have labour work on them."""
    busy = {r["site_id"] for r in db.rows(ctx.conn, "SELECT DISTINCT site_id FROM lb_work_orders WHERE company_id=? AND status='active'", (ctx.company_id,))}
    busy |= {r["site_id"] for r in db.rows(ctx.conn, "SELECT DISTINCT site_id FROM lb_attendance_days WHERE company_id=?", (ctx.company_id,))}
    return [s for s in db.rows(ctx.conn, "SELECT * FROM sites WHERE company_id=? ORDER BY code", (ctx.company_id,))
            if s["id"] in busy and a.sees_project(s["id"]) and a.can(scope.DLR_VIEW, s["id"])]


def all_projects(ctx: Ctx, day) -> dict:
    """One line per project for a date: status, headcount, who approved and when, engineers done and pending."""
    a = acc.load(ctx)
    acc.need(a, scope.DLR_VIEW, what="see the DLR register")
    d = att.parse_day(day)
    rows = []
    for s in _sites(ctx, a):
        state = _day_states(ctx, s["id"], d, d).get(d.isoformat())
        f = _figures(ctx, s["id"], d, d).get(d.isoformat())
        engineers, _, entries = att.engineer_rows(ctx, s["id"], d)
        with_work = [e for e in engineers if e["assigned"]]
        rows.append({"site_id": s["id"], "code": s["code"], "name": s["name"], "project_status": team.project_status(s),
                     "shown_status": state["shown_status"] if state else ds.NOT_ENTERED, "status_name": state["status_name"] if state else ds.STATUS_NAMES[ds.NOT_ENTERED],
                     "no_work_reason_name": state["no_work_reason_name"] if state else None,
                     "man_days": float(f["total"]) if f else 0.0, "headcount": f["headcount"] if f else 0,
                     "approved_by": sorted({att._name(ctx, e["confirmed_by"]) for e in entries if e["confirmed_by"]}) if state and state["status"] == ds.APPROVED else [],
                     "approved_at": state["approved_at"] if state else None,
                     "engineers_done": len([e for e in with_work if e["done"]]), "engineers_pending": len([e for e in with_work if not e["done"]])})
    return {"day": d.isoformat(), "today": core.today().isoformat(), "projects": rows}


def missing_for(ctx, site: dict, today: dt.date, back: int = MISSING_DAYS_BACK) -> list[dict]:
    """Past dates of one project with assigned vendors but no approved DLR and no no-work mark. No access check."""
    first, last = today - dt.timedelta(days=back), today - dt.timedelta(days=1)
    states = _day_states(ctx, site["id"], first, last)
    starts = [r["start_date"] for r in db.rows(ctx.conn, """SELECT w.start_date FROM lb_work_orders w WHERE w.site_id=? AND w.status='active'
                                                            AND EXISTS (SELECT 1 FROM lb_wo_engineers g WHERE g.wo_id=w.id AND g.removed_at IS NULL)""", (site["id"],))]
    if not starts:
        return []
    since = min((s or first.isoformat()) for s in starts)
    out = []
    for n in range((last - first).days + 1):
        d = (first + dt.timedelta(days=n)).isoformat()
        s = states.get(d)
        if d >= since and (not s or s["status"] == ds.OPEN):
            out.append({"site_id": site["id"], "code": site["code"], "name": site["name"], "day": d,
                        "shown_status": s["shown_status"] if s else ds.NOT_ENTERED, "status_name": s["status_name"] if s else ds.STATUS_NAMES[ds.NOT_ENTERED]})
    return out


def missing(ctx: Ctx) -> dict:
    a = acc.load(ctx)
    acc.need(a, scope.DLR_VIEW, what="see the DLR register")
    today, rows = core.today(), []
    for s in _sites(ctx, a):
        if team.project_status(s) == "active":
            rows += missing_for(ctx, s, today)
    return {"days_back": MISSING_DAYS_BACK, "missing": sorted(rows, key=lambda r: (r["day"], r["code"]), reverse=True)}


# ------------------------------------------------------------------ monthly attendance register (Excel)
def monthly_xlsx(ctx: Ctx, site_id, month) -> tuple[bytes, str]:
    """One sheet per vendor and work head: a row per day, a column per labour category (man-days)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter
    a = acc.load(ctx)
    site = att._site(ctx, site_id)
    acc.need(a, scope.DLR_VIEW, site["id"], "see the DLR register")
    first, last = parse_month(month)
    reports = {}
    for n in range((last - first).days + 1):
        d = first + dt.timedelta(days=n)
        if att.day_row(ctx, site["id"], d):
            reports[d] = dlr.report(ctx, site, d)
    sheets: dict[tuple, dict] = {}
    for d, rep in reports.items():
        for g in rep["rows"] + rep["provisional_rows"]:
            sh = sheets.setdefault((g["vendor"], g["work_head"], g["number"] or "Provisional"), {"days": {}, "cats": {}})
            sh["days"][d] = (g, rep)
            for c in rep["categories"]:
                if c["id"] in g["cells"]:
                    sh["cats"][c["id"]] = c["name"]
    wb = Workbook()
    wb.remove(wb.active)
    bold = Font(bold=True)
    used = set()
    for (vendor, head, number), sh in sorted(sheets.items()):
        title = "".join(ch for ch in ("%s %s" % (number.replace("/", "-"), vendor)) if ch not in '[]:*?/\\')[:31] or "Vendor"          # the number first: Excel cuts a sheet name at 31 characters
        while title in used:
            title = title[:28] + "-%d" % (len(used) + 1)
        used.add(title)
        ws = wb.create_sheet(title)
        cats = list(sh["cats"].items())
        ws.append(["%s: monthly labour attendance register" % site["name"]]); ws["A1"].font = Font(bold=True, size=13)
        ws.append(["Vendor", vendor, "", "Work head", head]); ws.append(["Work order", number, "", "Month", first.strftime("%B %Y")]); ws.append([])
        ws.append(["Date", "Day"] + [name for _, name in cats] + ["Own workers (man-days)", "Daily wage (man-days)", "Total man-days", "Overtime hours", "DLR status"])
        for c in ws[5]:
            c.font = bold; c.alignment = Alignment(wrap_text=True, vertical="top")
        sums = [0.0] * (len(cats) + 4)
        for n in range((last - first).days + 1):
            d = first + dt.timedelta(days=n)
            if d in sh["days"]:
                g, rep = sh["days"][d]
                vals = [g["cells"].get(cid, {"prw": 0, "nmr": 0})["prw"] + g["cells"].get(cid, {"prw": 0, "nmr": 0})["nmr"] for cid, _ in cats] + [g["man_days_prw"], g["man_days_nmr"], g["man_days"], g["ot_hours"]]
                sums = [x + y for x, y in zip(sums, vals)]
                ws.append([d.strftime("%d-%m-%Y"), d.strftime("%a")] + vals + [rep["status_name"]])
            else:
                rep = reports.get(d)
                ws.append([d.strftime("%d-%m-%Y"), d.strftime("%a")] + [None] * (len(cats) + 4) + [rep["status_name"] if rep and rep["shown_status"] == ds.NO_WORK else ""])
        ws.append(["Total", ""] + sums)
        for c in ws[ws.max_row]:
            c.font = bold
        ws.column_dimensions["A"].width = 13
        for i in range(3, len(cats) + 8):
            ws.column_dimensions[get_column_letter(i)].width = 14
        ws.freeze_panes = "C6"
    if not sheets:
        ws = wb.create_sheet("Register")
        ws.append(["No labour was entered on %s in %s." % (site["name"], first.strftime("%B %Y"))])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), "Labour-register-%s-%s" % (site["code"], first.isoformat()[:7])
