"""The web server: one endpoint per action, each running as one transaction."""
from __future__ import annotations

import json
import re
import os
import sqlite3
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from . import accounts, admin, billread, bills, pdfdocs, core, db, indents, insights, mailer, pos, receipts, storage, views
from .core import Ctx, Forbidden, NotFound
from .domain import model
from .domain.model import RuleError

WEB_DIR = Path(__file__).resolve().parents[2] / "web"
# Vercel rejects request bodies over 4.5 MB, so a smaller limit gives a clear message there.
MAX_UPLOAD = (4 if db.SERVERLESS else 10) * 1024 * 1024
ALLOWED = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".heic", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".dwg", ".txt"}

app = FastAPI(title="Navya Procure", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.add_middleware(GZipMiddleware, minimum_size=2048)   # the 12 MB reader engine travels as about 4 MB


def _seed_preview(conn):
    """An empty test (preview) database gets sample sites, logins and records, with the password set for previews."""
    password = os.environ.get("MIS_SEED_PASSWORD")
    if not (db.PREVIEW and password) or conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]:
        return
    from . import seed
    with db.tx(conn):
        seed.structure(conn, password)
    seed.demo(conn)


@app.on_event("startup")
def _prepare_database():
    conn = db.connect()
    try:
        db.init(conn)
        with db.tx(conn):
            from . import seed
            seed.fill_office_addresses(conn)
        _seed_preview(conn)
    finally:
        conn.close()
    try:
        storage.ensure_bucket()
    except storage.StorageError as e:  # the app still starts; uploads report the problem when used
        print("WARNING: file storage is not ready:", e)


@app.get("/api/health")
def health():
    """Liveness check for the host: confirms the database answers."""
    conn = db.connect()
    try:
        db.row(conn, "SELECT 1 AS ok")
    finally:
        conn.close()
    return {"ok": True, "files": storage.backend()}


@app.exception_handler(Forbidden)
async def _forbidden(_, e):
    return JSONResponse({"detail": str(e)}, status_code=403)


@app.exception_handler(NotFound)
async def _notfound(_, e):
    return JSONResponse({"detail": str(e)}, status_code=404)


@app.exception_handler(RuleError)
async def _rule(_, e):
    return JSONResponse({"detail": str(e)}, status_code=400)


async def _integrity(_, e):
    return JSONResponse({"detail": "That could not be saved: it conflicts with existing data"}, status_code=400)


for _cls in db.IntegrityError:
    app.add_exception_handler(_cls, _integrity)


def _token(request: Request) -> str:
    h = request.headers.get("authorization", "")
    return h[7:] if h.lower().startswith("bearer ") else ""


# Paths a person who must change their password may still use.
_OPEN_WHILE_CHANGING = ("/api/me", "/api/me/password", "/api/logout")


def _ctx(conn, request: Request) -> Ctx:
    ticket = request.query_params.get("ticket")
    if ticket and not _token(request) and ("/api/pdf/" in request.url.path or request.url.path.endswith("/file")):
        ctx = _ticket_ctx(conn, ticket, request.url.path)
    else:
        ctx = core.ctx_for_token(conn, _token(request))
    if ctx.row.get("must_change_password") and request.url.path not in _OPEN_WHILE_CHANGING:
        raise Forbidden("Change your password before continuing")
    return ctx


def _ticket_ctx(conn, ticket: str, path: str) -> Ctx:
    """A short-lived, single-use link for opening one PDF or file in a new tab, so the sign-in token never appears in a URL."""
    import datetime as _dt
    r = db.row(conn, "SELECT * FROM request_keys WHERE key=?", ("ticket:" + ticket,))
    if not r or r["result"] != path:
        raise Forbidden("This link has expired. Open the document again.")
    at = _dt.datetime.fromisoformat(str(r["at"]).replace(" ", "T")[:19])
    conn.execute("DELETE FROM request_keys WHERE key=?", ("ticket:" + ticket,))
    if hasattr(conn, "commit"):
        conn.commit()
    if _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None) - at > _dt.timedelta(minutes=2):
        raise Forbidden("This link has expired. Open the document again.")
    return core.make_ctx(conn, r["member_id"])


# Answers are remembered per sign-in and page. Several server instances run at once on Vercel, so each one
# first reads the database's change counter (one quick query) and drops everything it remembers when another
# instance has written since. Remembered answers also expire after two minutes, for date-based flags like overdue.
_CACHE_ON = os.environ.get("MIS_READ_CACHE", "1") != "0"
_ANSWERS: dict = {}
_SEEN = [None]


def _sync(conn) -> int:
    v = db.version(conn)
    if v != _SEEN[0]:
        _SEEN[0] = v
        _ANSWERS.clear()
        core.forget_who()
    return v


def read(request: Request, fn):
    import time
    conn = db.connect()
    try:
        v = _sync(conn)
        key = (v, _token(request), request.url.path, request.url.query)
        hit = _ANSWERS.get(key) if _CACHE_ON and _token(request) else None
        if hit and time.time() - hit[0] < 120:
            return hit[1]
        out = fn(_ctx(conn, request))
    finally:
        conn.close()
    if _CACHE_ON and _token(request) and isinstance(out, (dict, list)) and "/pdf/" not in request.url.path and "ticket" not in request.url.query:
        if len(_ANSWERS) > 400:
            _ANSWERS.clear()
        _ANSWERS[key] = (time.time(), out)
    return out


def write(request: Request, fn):
    """A request carrying an Idempotency-Key is done once: a retry after a timeout gets the first answer back
    instead of creating a second record."""
    key = (request.headers.get("idempotency-key") or "")[:80]
    conn = db.connect()
    try:
        with db.tx(conn):
            _sync(conn)
            ctx = _ctx(conn, request)
            if key:
                done = db.row(conn, "SELECT result FROM request_keys WHERE key=? AND member_id=?", ("req:" + key, ctx.id))
                if done:
                    return json.loads(done["result"] or "null")
            out = fn(ctx)
            if key:
                conn.execute("INSERT INTO request_keys(key, member_id, result, at) VALUES (?,?,?,?)",
                             ("req:" + key, ctx.id, json.dumps(out, default=str), core.now()))
            return out
    finally:
        conn.close()


def remarks(data: dict) -> str:
    return (data or {}).get("remarks") or ""


# ------------------------------------------------------------------ session
@app.post("/api/login")
def login(request: Request, data: dict = Body(...)):
    conn = db.connect()
    addr = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "") or "").split(",")[0].strip()
    try:
        with db.tx(conn):
            token = accounts.login(conn, data.get("identifier") or data.get("email"), data.get("password"), addr)
            ctx = core.ctx_for_token(conn, token)
            return {"token": token, "user": _me(ctx)}
    finally:
        conn.close()


@app.post("/api/logout")
def logout(request: Request):
    conn = db.connect()
    try:
        conn.execute("DELETE FROM sessions WHERE token=?", (_token(request),))
    finally:
        conn.close()
    return {"ok": True}


def _me(ctx: Ctx) -> dict:
    m = ctx.me
    role = db.row(ctx.conn, "SELECT name FROM roles WHERE company_id=? AND key=?", (ctx.company_id, m.role))
    return {"id": m.id, "name": m.name, "email": ctx.row["email"], "role": m.role, "role_name": role["name"] if role else m.role,
            "permissions": sorted(m.permissions), "site_ids": sorted(m.site_ids), "po_limit": None if m.po_limit is None else float(m.po_limit),
            "reports_to": ctx.members[m.reports_to].name if m.reports_to else None,
            "company": db.row(ctx.conn, "SELECT id, code, name FROM companies WHERE id=?", (ctx.company_id,)),
            "username": ctx.row["username"], "phone": ctx.row["phone"], "must_change_password": bool(ctx.row["must_change_password"]),
            "unread": ctx.conn.execute("SELECT COUNT(*) FROM notifications WHERE member_id=? AND read=0", (m.id,)).fetchone()[0]}


@app.get("/api/me")
def me(request: Request):
    return read(request, _me)


@app.post("/api/me/password")
def change_password(request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: accounts.change_password(ctx, data.get("current"), data.get("new")))


@app.put("/api/me/profile")
def update_profile(request: Request, data: dict = Body(...)):
    def go(ctx: Ctx):
        accounts.update_profile(ctx, data)
        return _me(core.make_ctx(ctx.conn, ctx.id))
    return write(request, go)


@app.post("/api/signup")
def signup(data: dict = Body(...)):
    conn = db.connect()
    try:
        with db.tx(conn):
            accounts.signup(conn, data)
            return {"pending": True, "message": "Your account request has been sent. You can sign in once an administrator approves it."}
    finally:
        conn.close()


@app.post("/api/password-reset-request")
def password_reset_request(data: dict = Body(...)):
    conn = db.connect()
    try:
        with db.tx(conn):
            return accounts.request_reset(conn, data.get("identifier"))
    finally:
        conn.close()


@app.post("/api/ticket")
def ticket(request: Request, data: dict = Body(...)):
    import secrets
    path = str(data.get("path") or "")
    if not (path.startswith("/api/pdf/") or (path.startswith("/api/documents/") and path.endswith("/file"))):
        raise RuleError("Tickets are only for documents")
    def go(ctx: Ctx):
        t = secrets.token_urlsafe(24)
        ctx.conn.execute("DELETE FROM request_keys WHERE key LIKE 'ticket:%' AND at < ?", (core.now()[:10],))
        ctx.conn.execute("INSERT INTO request_keys(key, member_id, result, at) VALUES (?,?,?,?)", ("ticket:" + t, ctx.id, path, core.now()))
        return {"ticket": t}
    return write(request, go)


@app.get("/api/lookups")
def lookups(request: Request):
    def go(ctx: Ctx):
        c = ctx.conn
        sites = db.rows(c, "SELECT s.*, o.name office_name, o.code office_code FROM sites s JOIN offices o ON o.id=s.office_id WHERE s.company_id=? ORDER BY s.name", (ctx.company_id,))
        roles = db.rows(c, "SELECT key, name, permissions, default_po_limit, unlimited FROM roles WHERE company_id=? ORDER BY name", (ctx.company_id,))
        for r in roles:
            r["permissions"] = json.loads(r["permissions"])
        buyers = [{"id": m.id, "name": m.name, "local": not m.can(model.PO_CREATE)} for m in ctx.members.values() if m.can(model.PO_CREATE) or m.can(model.LOCAL_BUY)]
        people = [{"id": m.id, "name": m.name, "role": m.role, "active": m.active} for m in ctx.members.values()]
        # Site staff see only their own sites, and only the names of people (no roles or limits of others).
        if not (ctx.me.can(model.ADMIN) or ctx.me.can(model.PO_CREATE) or ctx.me.can(model.PO_VIEW_COMPANY)):
            sites = [s for s in sites if s["id"] in ctx.me.site_ids] or sites[:0]
            for s in sites:
                s.pop("budget", None)
            roles = [r for r in roles if r["key"] == ctx.me.role]
        return {"sites": sites, "offices": db.rows(c, "SELECT * FROM offices WHERE company_id=? ORDER BY name", (ctx.company_id,)),
                "vendors": db.rows(c, "SELECT * FROM vendors WHERE company_id=? ORDER BY name", (ctx.company_id,))
                if (ctx.me.can(model.PO_CREATE) or ctx.me.can(model.VENDOR_MANAGE) or ctx.me.can(model.ADMIN) or ctx.me.can(model.PO_VIEW_COMPANY) or ctx.me.can(model.PO_APPROVE))
                else db.rows(c, "SELECT id, name FROM vendors WHERE company_id=? ORDER BY name", (ctx.company_id,)),
                "roles": roles, "buyers": buyers, "people": people,
                "permissions": sorted(model.ALL_PERMISSIONS),
                "settings": {r["key"]: r["value"] for r in db.rows(c, "SELECT key, value FROM settings WHERE company_id=?", (ctx.company_id,))},
                "company": db.row(c, "SELECT * FROM companies WHERE id=?", (ctx.company_id,))}
    return read(request, go)


@app.get("/api/dashboard")
def dashboard(request: Request, from_: str = Query("", alias="from"), to: str = ""):
    return read(request, lambda ctx: views.dashboard(ctx, _day_arg(from_), _day_arg(to)))


def _day_arg(v: str) -> str:
    """A 'YYYY-MM-DD' query value, or '' for anything else."""
    return v if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v or "") else ""


@app.get("/api/reports")
def reports(request: Request, from_: str = Query("", alias="from"), to: str = ""):
    return read(request, lambda ctx: views.reports(ctx, _day_arg(from_), _day_arg(to)))


@app.get("/api/org")
def org(request: Request):
    def go(ctx: Ctx):
        if not ctx.me.can(model.ADMIN):
            raise Forbidden("The people list is for administrators")
        return views.org(ctx)
    return read(request, go)


@app.get("/api/structure-check")
def structure(request: Request):
    def go(ctx: Ctx):
        if not ctx.me.can(model.ADMIN):
            raise Forbidden("This check is for administrators")
        return {"problems": admin.structure_report(ctx)}
    return read(request, go)


@app.get("/api/events")
def events(request: Request, limit: int = 200):
    def go(ctx: Ctx):
        if not any(ctx.me.can(x) for x in (model.ADMIN, model.PO_APPROVE, model.PO_CLOSE, model.INDENT_APPROVE)):
            raise Forbidden("The activity log is for approvers, the procurement manager and administrators")
        out = db.rows(ctx.conn, "SELECT * FROM events WHERE company_id=? ORDER BY id DESC LIMIT ?", (ctx.company_id, min(limit, 500)))
        for e in out:
            e["actor"] = views.name(ctx, e.pop("actor_id")) or "System"
            e["payload"] = json.loads(e["payload"] or "{}")
        return out
    return read(request, go)


# ------------------------------------------------------------------ notifications
@app.get("/api/notifications")
def notifications(request: Request):
    return read(request, lambda ctx: db.rows(ctx.conn, "SELECT * FROM notifications WHERE member_id=? ORDER BY id DESC LIMIT 60", (ctx.id,)))


@app.post("/api/notifications/read")
def notifications_read(request: Request, data: dict = Body(default={})):
    def go(ctx: Ctx):
        if data.get("id"):
            ctx.conn.execute("UPDATE notifications SET read=1 WHERE id=? AND member_id=?", (data["id"], ctx.id))
        else:
            ctx.conn.execute("UPDATE notifications SET read=1 WHERE member_id=?", (ctx.id,))
        return {"ok": True}
    return write(request, go)


# ------------------------------------------------------------------ indents
@app.get("/api/without-po")
def without_po(request: Request):
    return read(request, views.list_without_po)


@app.get("/api/indents")
def indents_list(request: Request):
    return read(request, views.list_indents)


@app.get("/api/indents/{iid}")
def indents_get(iid: str, request: Request):
    return read(request, lambda ctx: views.indent_detail(ctx, iid))


@app.post("/api/indents")
def indents_create(request: Request, data: dict = Body(...)):
    def go(ctx):
        i = indents.save_draft(ctx, data)
        return views.indent_detail(ctx, indents.submit(ctx, i["id"], bool(data.get("allow_duplicate")))["id"] if data.get("submit") else i["id"])
    return write(request, go)


@app.put("/api/indents/{iid}")
def indents_update(iid: str, request: Request, data: dict = Body(...)):
    def go(ctx):
        indents.save_draft(ctx, data, iid)
        if data.get("submit"):
            indents.submit(ctx, iid, bool(data.get("allow_duplicate")))
        return views.indent_detail(ctx, iid)
    return write(request, go)


@app.delete("/api/indents/{iid}")
def indents_delete(iid: str, request: Request):
    return write(request, lambda ctx: indents.delete_draft(ctx, iid) or {"ok": True})


INDENT_ACTIONS = {
    "submit": lambda c, i, d: indents.submit(c, i, bool(d.get("allow_duplicate"))),
    "approve": lambda c, i, d: indents.approve(c, i, remarks(d), d.get("lines")),
    "cancel": lambda c, i, d: indents.cancel_approved(c, i, remarks(d)),
    "return": lambda c, i, d: indents.send_back(c, i, remarks(d), False),
    "reject": lambda c, i, d: indents.send_back(c, i, remarks(d), True),
    "escalate": lambda c, i, d: indents.escalate(c, i, remarks(d)),
    "take-over": lambda c, i, d: indents.take_over(c, i, remarks(d)),
    "assign": lambda c, i, d: indents.assign(c, i, d.get("buyer_id")),
    "dispatch": lambda c, i, d: (indents.dispatch(c, i, d.get("lines"), remarks(d), d.get("source"), d.get("expected_date")),
                                  bills.add(c, i, d["bill"]) if d.get("bill") else None),
    "add-bill": lambda c, i, d: bills.add(c, i, d),
    "remove-bill": lambda c, i, d: bills.remove(c, i, d.get("bill_id")),
    "close-short": lambda c, i, d: indents.close_short(c, i, remarks(d)),
}


@app.post("/api/indents/{iid}/duplicate")
def indent_duplicate(iid: str, request: Request):
    def go(ctx):
        return views.indent_detail(ctx, insights.duplicate_indent(ctx, iid)["id"])
    return write(request, go)


@app.post("/api/indents/{iid}/{action}")
def indents_action(iid: str, action: str, request: Request, data: dict = Body(default={})):
    fn = INDENT_ACTIONS.get(action)
    if not fn:
        raise NotFound("Unknown action")
    def go(ctx):
        fn(ctx, iid, data)
        return views.indent_detail(ctx, iid)
    return write(request, go)


# ------------------------------------------------------------------ purchase orders
@app.get("/api/pos")
def pos_list(request: Request):
    return read(request, views.list_pos)


@app.get("/api/pos/{pid}")
def pos_get(pid: str, request: Request):
    return read(request, lambda ctx: views.po_detail(ctx, pid))


@app.post("/api/pos")
def pos_create(request: Request, data: dict = Body(...)):
    def go(ctx):
        p = pos.save_draft(ctx, data)
        return views.po_detail(ctx, p["id"])
    return write(request, go)


@app.put("/api/pos/{pid}")
def pos_update(pid: str, request: Request, data: dict = Body(...)):
    def go(ctx):
        pos.save_draft(ctx, data, pid)
        return views.po_detail(ctx, pid)
    return write(request, go)


PO_ACTIONS = {
    "submit": lambda c, i, d: pos.submit(c, i),
    "approve": lambda c, i, d: pos.approve(c, i, remarks(d)),
    "reject": lambda c, i, d: pos.reject(c, i, remarks(d)),
    "return": lambda c, i, d: pos.return_for_correction(c, i, remarks(d)),
    "escalate": lambda c, i, d: pos.escalate(c, i, remarks(d)),
    "take-over": lambda c, i, d: pos.take_over(c, i, remarks(d)),
    "issue": lambda c, i, d: pos.issue(c, i),
    "amend": lambda c, i, d: pos.amend(c, i, remarks(d)),
    "cancel": lambda c, i, d: pos.cancel(c, i, remarks(d)),
    "close": lambda c, i, d: pos.close(c, i, remarks(d)),
    "link-indent": lambda c, i, d: pos.link_indent(c, i, d.get("indent_id") or ""),
    "email": lambda c, i, d: mailer.email_po(c, i, d),
    "sent": lambda c, i, d: pos.sent_to_vendor(c, i, d.get("channel") or "", d.get("to") or ""),
}


@app.post("/api/pos/{pid}/{action}")
def pos_action(pid: str, action: str, request: Request, data: dict = Body(default={})):
    fn = PO_ACTIONS.get(action)
    if not fn:
        raise NotFound("Unknown action")
    def go(ctx):
        fn(ctx, pid, data)
        return views.po_detail(ctx, pid)
    return write(request, go)


# ------------------------------------------------------------------ receipts
@app.get("/api/receipts")
def receipts_list(request: Request):
    return read(request, views.list_grns)


@app.get("/api/receivable")
def receivable(request: Request):
    return read(request, views.receivable)


@app.get("/api/receipts/{gid}")
def receipts_get(gid: str, request: Request):
    return read(request, lambda ctx: views.grn_detail(ctx, gid))


@app.post("/api/receipts")
def receipts_create(request: Request, data: dict = Body(...)):
    def go(ctx):
        g = receipts.receive(ctx, data)
        return views.grn_detail(ctx, g["id"])
    return write(request, go)


@app.post("/api/receipts/{gid}/reverse")
def receipts_reverse(gid: str, request: Request, data: dict = Body(default={})):
    def go(ctx):
        receipts.reverse(ctx, gid, remarks(data))
        return views.grn_detail(ctx, gid)
    return write(request, go)


# ------------------------------------------------------------------ local purchases
@app.get("/api/local")
def local_list(request: Request):
    return read(request, views.list_lps)


@app.get("/api/local/{lid}")
def local_get(lid: str, request: Request):
    return read(request, lambda ctx: views.lp_detail(ctx, lid))


@app.post("/api/local")
def local_create(request: Request, data: dict = Body(...)):
    def go(ctx):
        lp = receipts.record_local(ctx, data)
        return views.lp_detail(ctx, lp["id"])
    return write(request, go)


@app.post("/api/local/{lid}/{action}")
def local_action(lid: str, action: str, request: Request, data: dict = Body(default={})):
    if action not in ("approve", "reject", "take-over"):
        raise NotFound("Unknown action")
    def go(ctx):
        if action == "take-over":
            receipts.take_over_local(ctx, lid, remarks(data))
        else:
            receipts.decide_local(ctx, lid, action == "approve", remarks(data))
        return views.lp_detail(ctx, lid)
    return write(request, go)


# ------------------------------------------------------------------ vendors and administration
@app.post("/api/vendors")
def vendors_create(request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: admin.save_vendor(ctx, data))


@app.put("/api/vendors/{vid}")
def vendors_update(vid: str, request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: admin.save_vendor(ctx, data, vid))


@app.post("/api/admin/users")
def users_create(request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: admin.create_user(ctx, data))


@app.put("/api/admin/users/{uid}")
def users_update(uid: str, request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: admin.update_user(ctx, uid, data))


@app.delete("/api/admin/users/{uid}")
def users_delete(uid: str, request: Request):
    return write(request, lambda ctx: admin.delete_user(ctx, uid))


@app.delete("/api/admin/roles/{key}")
def roles_delete(key: str, request: Request):
    return write(request, lambda ctx: admin.delete_role(ctx, key))


@app.delete("/api/admin/signups/{uid}")
def signup_reject(uid: str, request: Request):
    return write(request, lambda ctx: admin.reject_signup(ctx, uid))


@app.post("/api/admin/offices")
def offices_create(request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: admin.save_office(ctx, data))


@app.put("/api/admin/offices/{oid}")
def offices_update(oid: str, request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: admin.save_office(ctx, data, oid))


@app.post("/api/admin/sites")
def sites_create(request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: admin.save_site(ctx, data))


@app.put("/api/admin/sites/{sid}")
def sites_update(sid: str, request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: admin.save_site(ctx, data, sid))


@app.delete("/api/admin/sites/{sid}")
def sites_delete(sid: str, request: Request):
    return write(request, lambda ctx: admin.delete_site(ctx, sid))


@app.put("/api/admin/roles/{key}")
def roles_save(key: str, request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: admin.save_role(ctx, key, data))


@app.put("/api/admin/settings")
def settings_save(request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: admin.save_settings(ctx, data))


@app.put("/api/admin/company")
def company_save(request: Request, data: dict = Body(...)):
    return write(request, lambda ctx: admin.save_company(ctx, data))


# ------------------------------------------------------------------ documents
@app.post("/api/documents")
async def upload(request: Request, file: UploadFile = File(...), entity_type: str = Form(""), entity_id: str = Form(""), category: str = Form("other"), item_id: str = Form("")):
    blob = await file.read()
    if len(blob) > MAX_UPLOAD:
        raise RuleError("The file is larger than %d MB" % (MAX_UPLOAD // (1024 * 1024)))
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED:
        raise RuleError("This file type is not allowed. Use PDF, an image, or an office document.")
    if not blob:
        raise RuleError("The file is empty")

    def go(ctx: Ctx):
        etype, eid = entity_type or None, entity_id or None
        if eid:
            _check_attach(ctx, etype, eid)
        iid = item_id or None
        if iid:
            tbl = {"indent": "indent_items", "po": "po_items"}.get(etype)
            parent = {"indent": "indent_id", "po": "po_id"}.get(etype)
            if not tbl or not eid or not db.row(ctx.conn, "SELECT 1 FROM %s WHERE id=? AND %s=?" % (tbl, parent), (iid, eid)):
                raise RuleError("That item is not on this document")
        did = db.new_id()
        stored = did + ext
        try:
            storage.put(stored, blob, file.content_type)
        except storage.StorageError as e:
            raise RuleError(str(e))
        ctx.conn.execute("INSERT INTO documents(id, company_id, entity_type, entity_id, category, filename, stored_name, mime, size, uploaded_by, item_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (did, ctx.company_id, etype, eid, category, Path(file.filename).name, stored, file.content_type, len(blob), ctx.id, iid))
        if eid:
            core.log(ctx.conn, etype, eid, ctx.id, "Attached %s" % Path(file.filename).name)
        return db.row(ctx.conn, "SELECT id, category, filename, mime, size, entity_type, entity_id, item_id FROM documents WHERE id=?", (did,))
    return write(request, go)


@app.post("/api/local/read-bill")
def read_bill(request: Request, data: dict = Body(...)):
    """Read an uploaded bill (its own text, or the text the browser read from a photo) for the form to fill. Nothing is saved."""
    def go(ctx: Ctx):
        if not any(ctx.me.can(p) for p in (model.RECEIPT_RECORD, model.PO_CLOSE, model.PO_CREATE, model.LOCAL_BUY)):
            raise Forbidden("Only a storekeeper or a buyer records bills")
        d = db.row(ctx.conn, "SELECT * FROM documents WHERE id=? AND company_id=? AND uploaded_by=?", (str(data.get("document_id") or ""), ctx.company_id, ctx.id))
        if not d:
            raise NotFound("File not found")
        text = data.get("text")
        blob = None
        if not isinstance(text, str):
            text = None
            try:
                blob = storage.get(d["stored_name"])
            except storage.StorageError:
                raise RuleError("The file store could not be reached. Try again shortly.")
            if blob is None:
                raise NotFound("The stored file is missing")
        try:
            return {"bill": billread.read_bill(blob, d["mime"], text[:20000] if text else text)}
        except billread.BillReadError as e:
            return {"error": str(e)}
    return write(request, go)


def _check_attach(ctx: Ctx, etype: str, eid: str) -> None:
    if etype == "indent":
        i = indents.load(ctx, eid)
        if not ((i["created_by"] == ctx.id and i["status"] in indents.EDITABLE) or ctx.me.can(model.PO_CREATE)):
            raise Forbidden("You cannot attach files to this indent now")
    elif etype == "po":
        p = pos.load(ctx, eid)
        if not (ctx.me.can(model.PO_CREATE) and p["status"] not in ("closed", "cancelled")):
            raise Forbidden("You cannot attach files to this purchase order")
    else:
        raise RuleError("Files can be attached to indents and purchase orders")


def _doc_for(ctx: Ctx, did: str) -> dict:
    d = db.row(ctx.conn, "SELECT * FROM documents WHERE id=? AND company_id=?", (did, ctx.company_id))
    if not d:
        raise NotFound("File not found")
    ok = d["uploaded_by"] == ctx.id or ctx.me.can(model.ADMIN)
    if d["entity_type"] == "indent" and views.bill_hidden(ctx, did):
        ok = False
    elif not ok and d["entity_type"] == "indent":
        ok = views.can_see_indent(ctx, db.row(ctx.conn, "SELECT * FROM indents WHERE id=?", (d["entity_id"],)))
    elif not ok and d["entity_type"] == "po":
        ok = views.can_see_po(ctx, db.row(ctx.conn, "SELECT * FROM pos WHERE id=?", (d["entity_id"],)))
    elif not ok and d["entity_type"] == "grn":
        ok = views.can_see_grn(ctx, db.row(ctx.conn, "SELECT * FROM grns WHERE id=?", (d["entity_id"],)))
    elif not ok and d["entity_type"] == "lp":
        ok = views.can_see_lp(ctx, db.row(ctx.conn, "SELECT * FROM local_purchases WHERE id=?", (d["entity_id"],)))
    if not ok:
        raise Forbidden("You cannot open this file")
    return d


@app.get("/api/pdf/{kind}/{rid}")
def pdf_document(kind: str, rid: str, request: Request, download: int = 0):
    build = pdfdocs.BUILDERS.get(kind)
    if not build:
        raise NotFound("Unknown document")
    data, ref = read(request, lambda ctx: build(ctx, rid))
    safe = "".join(c if c.isalnum() or c in "-_." else "-" for c in ref)
    return Response(content=data, media_type="application/pdf",
                    headers={"Content-Disposition": '%s; filename="%s.pdf"' % ("attachment" if download else "inline", safe), "Cache-Control": "no-store"})


@app.get("/api/documents/{did}/file")
def download(did: str, request: Request):
    d = read(request, lambda ctx: _doc_for(ctx, did))
    try:
        blob = storage.get(d["stored_name"])
    except storage.StorageError:
        raise RuleError("The file store could not be reached. Try again shortly.")
    if blob is None:
        raise NotFound("The stored file is missing")
    return Response(content=blob, media_type=d["mime"] or "application/octet-stream",
                    headers={"Content-Disposition": 'inline; filename="%s"' % d["filename"].replace('"', "")})


@app.delete("/api/documents/{did}")
def delete_doc(did: str, request: Request):
    def go(ctx: Ctx):
        d = _doc_for(ctx, did)
        if d["uploaded_by"] != ctx.id and not ctx.me.can(model.ADMIN):
            raise Forbidden("Only the person who attached a file can remove it")
        if d["entity_type"] in ("grn", "lp"):
            raise RuleError("Files on a receipt or a local purchase cannot be removed")
        if db.row(ctx.conn, "SELECT 1 AS x FROM indent_bills WHERE document_id=?", (did,)):
            raise RuleError("This file is a recorded bill. Remove the bill first.")
        if d["entity_type"] == "indent":
            i = indents.load(ctx, d["entity_id"])
            if i["status"] not in indents.EDITABLE and not ctx.me.can(model.PO_CREATE):
                raise RuleError("This indent has been submitted: its files are locked")
        ctx.conn.execute("DELETE FROM documents WHERE id=?", (did,))
        storage.delete(d["stored_name"])
        if d["entity_id"]:
            core.log(ctx.conn, d["entity_type"], d["entity_id"], ctx.id, "Removed %s" % d["filename"])
        return {"ok": True}
    return write(request, go)


@app.get("/api/budgets")
def budgets(request: Request):
    return read(request, insights.budgets)


@app.get("/api/vendor-stats")
def vendor_stats(request: Request, from_: str = Query("", alias="from"), to: str = ""):
    def go(ctx: Ctx):
        if not any(ctx.me.can(p) for p in (model.VENDOR_MANAGE, model.PO_CREATE, model.PO_VIEW_COMPANY, model.ADMIN)):
            raise Forbidden("Your role cannot see vendor figures")
        return insights.vendor_stats(ctx, _day_arg(from_), _day_arg(to))
    return read(request, go)


@app.get("/api/search")
def search(request: Request, q: str = ""):
    return read(request, lambda ctx: insights.search(ctx, q))


@app.get("/api/catalogue")
def catalogue(request: Request):
    return read(request, insights.catalogue)


@app.post("/api/comments/{etype}/{eid}")
def comment(etype: str, eid: str, request: Request, data: dict = Body(...)):
    if etype not in ("indent", "po"):
        raise NotFound("Unknown record type")
    def go(ctx):
        insights.add_comment(ctx, etype, eid, data.get("body"))
        return insights.comments(ctx, etype, eid)
    return write(request, go)


# ------------------------------------------------------------------ labour module (v2/docs/labour/design.md)
from .labour import router as labour_router  # noqa: E402

labour_router.register(app, read, write)


class _NoCacheStatic(StaticFiles):
    """Screens change often while this is under development: always revalidate."""
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        # The bundled photo reader never changes: keep it on the phone for a year instead of asking again.
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable" if path.replace("\\", "/").startswith("vendor/") else "no-cache"
        return resp


if WEB_DIR.exists():
    app.mount("/", _NoCacheStatic(directory=str(WEB_DIR), html=True), name="web")
