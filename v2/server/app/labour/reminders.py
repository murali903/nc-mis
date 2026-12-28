"""Timed notices of the labour module. Nothing here runs by itself: a scheduler calls the endpoint
/api/labour/cron/{job} (router.py), which calls `run`. Each job is safe to call more than once a day:
a person is not sent the same notice twice.

  entry    (9:30)   every Site Engineer with vendors not filled today is told which
  board    (10:00)  the PM and QS of each project are told how many engineers are done and pending
  late     (any time, call every 15 minutes)  once the "DLR entry due by" time set in Labour settings has
                    passed, every Site Engineer still pending is told in the app and by WhatsApp
  daily    (10:00 next day and after)  missing DLRs of past dates go to the PM and the Managing Partner;
                    days still waiting for confirmation go to whoever confirms them; provisional
                    entries older than a week go to the PM and QS

Times are when the scheduler calls; the jobs themselves only look at today's date in India.
"""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

from .. import core, db
from . import attendance as att
from . import mailer, masters, register, schema, team, whatsapp

JOBS = ("entry", "board", "daily", "late")
PROVISIONAL_DAYS = 7


def _once(conn, member_ids, mark: str, text: str, link: str) -> int:
    """Notifies each person unless a notice starting with the same mark was already sent to them today."""
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=20)).strftime("%Y-%m-%d %H:%M:%S")
    sent = 0
    for m in {x for x in member_ids if x}:
        if not db.row(conn, "SELECT 1 FROM notifications WHERE member_id=? AND link=? AND at>=? AND substr(text, 1, ?)=?", (m, link, since, len(mark), mark)):
            mailer.tell(conn, [m], text, link)
            sent += 1
    return sent


def _team(conn, site_id: str, roles: tuple) -> list[str]:
    return [r["member_id"] for r in db.rows(conn, "SELECT member_id, role FROM lb_project_members WHERE site_id=? AND active=1", (site_id,)) if r["role"] in roles]


def run(conn, job: str) -> dict:
    """Runs one job for every company on this database. Returns what was sent, for the scheduler's log."""
    if job not in JOBS or not schema.installed(conn):
        return {"job": job, "sent": 0, "ran": False}
    today, sent = core.today(), 0
    messages: list = []          # WhatsApp messages, sent by the caller after the database work is committed
    for co in db.rows(conn, "SELECT id FROM companies"):
        ctx = SimpleNamespace(conn=conn, company_id=co["id"], members=core.build_members(conn, co["id"]), id=None)
        partners = [r["member_id"] for r in db.rows(conn, "SELECT g.member_id FROM lb_global_roles g JOIN members m ON m.id=g.member_id WHERE m.company_id=? AND g.role='managing_partner'", (co["id"],))]
        for site in db.rows(conn, "SELECT * FROM sites WHERE company_id=?", (co["id"],)):
            if team.project_status(site) != "active":
                continue
            day_row = att.day_row(ctx, site["id"], today)
            board_link = "#/labour/board/%s/%s" % (site["id"], today.isoformat())
            if job in ("entry", "board") and not (day_row and day_row["status"] != "open"):
                rows, _, _ = att.engineer_rows(ctx, site["id"], today)
                rows = [r for r in rows if r["assigned"]]
                if job == "entry":
                    for r in rows:
                        if r["pending"] and not r["absent"]:
                            mark = "Labour count pending for %s on %s" % (site["code"], today.isoformat())
                            sent += _once(conn, [r["member_id"]], mark, "%s: %s" % (mark, ", ".join(p["vendor"] for p in r["pending"])),
                                          "#/labour/entry/%s/%s" % (site["id"], today.isoformat()))
                elif rows:
                    mark = "DLR status for %s today" % site["code"]
                    done = len([r for r in rows if r["done"]])
                    sent += _once(conn, _team(conn, site["id"], ("pm", "qs")), mark, "%s: %d of %d site engineers done, %d pending" % (mark, done, len(rows), len(rows) - done), board_link)
            if job == "late" and not (day_row and day_row["status"] != "open") and core.ist().strftime("%H:%M") >= masters.setting(ctx, co["id"], "dlr_entry_due"):
                rows, _, _ = att.engineer_rows(ctx, site["id"], today)
                for r in rows:
                    if r["assigned"] and r["pending"] and not r["absent"]:
                        mark = "Labour count is late for %s on %s" % (site["code"], today.isoformat())
                        text = "%s: %s" % (mark, ", ".join(p["vendor"] for p in r["pending"]))
                        if _once(conn, [r["member_id"]], mark, text, "#/labour/entry/%s/%s" % (site["id"], today.isoformat())):
                            sent += 1
                            phone = db.row(conn, "SELECT phone FROM members WHERE id=?", (r["member_id"],))["phone"]
                            messages.append((phone, text))
            if job == "daily":
                gaps = register.missing_for(ctx, site, today)
                if gaps:
                    mark = "Missing DLR on %s" % site["code"]
                    text = "%s: %d past date%s not approved (%s)" % (mark, len(gaps), "" if len(gaps) == 1 else "s", ", ".join(g["day"] for g in gaps[-5:]))
                    sent += _once(conn, _team(conn, site["id"], ("pm",)) + partners, mark, text, "#/labour/dlr")
                    for g in gaps:
                        if g["shown_status"] == "awaiting":
                            d = att.day_row(ctx, site["id"], dt.date.fromisoformat(g["day"]))
                            waiting = set()
                            for e in db.rows(conn, "SELECT engineer_id FROM lb_attendance_entries WHERE day_id=? AND confirmed_at IS NULL", (d["id"],)):
                                c = att._confirmer_or_none(ctx, e["engineer_id"])
                                if c:
                                    waiting.add(c)
                            mark2 = "Labour entries for %s on %s are waiting" % (site["code"], g["day"])
                            sent += _once(conn, waiting, mark2, mark2 + " for your confirmation", "#/labour/dlr/%s/%s" % (site["id"], g["day"]))
                old = db.row(conn, """SELECT COUNT(*) n FROM lb_attendance_entries e JOIN lb_attendance_days d ON d.id=e.day_id
                                      WHERE d.site_id=? AND e.wo_id IS NULL AND d.day<=?""", (site["id"], (today - dt.timedelta(days=PROVISIONAL_DAYS)).isoformat()))["n"]
                if old:
                    mark = "Provisional labour on %s" % site["code"]
                    sent += _once(conn, _team(conn, site["id"], ("pm", "qs")), mark,
                                  "%s: %d entr%s older than %d days with no approved work order" % (mark, old, "y" if old == 1 else "ies", PROVISIONAL_DAYS), "#/labour/work-orders")
    out = {"job": job, "sent": sent, "ran": True}
    if messages:
        out["messages"] = messages
    return out
