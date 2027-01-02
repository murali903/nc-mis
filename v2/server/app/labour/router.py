"""Every labour endpoint, under /api/labour. Nothing else in the module knows about the web framework.

`register` is called once from app/main.py, which hands over its own `read` and `write` wrappers
(sign-in, one transaction per action, repeat-safe writes), so this module behaves like the rest of
the application without importing main.
"""
from __future__ import annotations

import hmac
import os

from fastapi import Body, FastAPI, File, Request, UploadFile
from fastapi.responses import Response

from .. import db
from ..core import NotFound
from . import access, attendance, bills, dlr, home, inbox, masters, payments, wo_revisions, pdf, register as reg, reminders, sheets, tally, team, vendors, weekly, whatsapp, work_orders

PREFIX = "/api/labour"


def register(app: FastAPI, app_read, app_write) -> None:
    # Every endpoint but `status` first checks that the module's tables are on this database.
    def read(request: Request, fn):
        return app_read(request, access.installed_only(fn))

    def write(request: Request, fn):
        return app_write(request, access.installed_only(fn))

    # ------------------------------------------------------------------ module and team
    @app.get(PREFIX + "/status")
    def labour_status(request: Request):
        return app_read(request, team.status)

    @app.get(PREFIX + "/waiting")
    def labour_waiting(request: Request):
        return read(request, inbox.waiting)

    @app.get(PREFIX + "/projects")
    def labour_projects(request: Request):
        return read(request, team.list_projects)

    @app.get(PREFIX + "/projects/{site_id}")
    def labour_project(site_id: str, request: Request):
        return read(request, lambda ctx: team.get_project(ctx, site_id))

    @app.put(PREFIX + "/projects/{site_id}")
    def labour_project_update(site_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: team.update_project(ctx, site_id, data))

    @app.put(PREFIX + "/projects/{site_id}/team")
    def labour_team_member(site_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: team.set_team_member(ctx, site_id, data))

    @app.get(PREFIX + "/people")
    def labour_people(request: Request):
        return read(request, team.people)

    @app.put(PREFIX + "/global-roles")
    def labour_global_role(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: team.set_global_role(ctx, data))

    @app.put(PREFIX + "/limits")
    def labour_limit(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: team.set_limit(ctx, data))

    # ------------------------------------------------------------------ masters
    @app.get(PREFIX + "/work-head-names")
    def labour_work_head_names(request: Request):
        return read(request, masters.work_head_names)

    @app.post(PREFIX + "/work-head-names")
    def labour_work_head_name_add(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: masters.add_work_head_name(ctx, data))

    @app.get(PREFIX + "/projects/{site_id}/work-heads")
    def labour_work_heads(site_id: str, request: Request):
        return read(request, lambda ctx: masters.work_heads(ctx, site_id))

    @app.post(PREFIX + "/projects/{site_id}/work-heads")
    def labour_work_head_add(site_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: masters.add_work_head(ctx, site_id, data))

    @app.get(PREFIX + "/work-heads/{work_head_id}")
    def labour_work_head(work_head_id: str, request: Request):
        return read(request, lambda ctx: masters.work_head(ctx, work_head_id))

    @app.put(PREFIX + "/work-heads/{work_head_id}")
    def labour_work_head_update(work_head_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: masters.update_work_head(ctx, work_head_id, data))

    @app.post(PREFIX + "/work-heads/{work_head_id}/sub-heads")
    def labour_sub_head_add(work_head_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: masters.add_sub_head(ctx, work_head_id, data))

    @app.post(PREFIX + "/work-heads/{work_head_id}/sub-heads/upload")
    async def labour_sub_heads_upload(work_head_id: str, request: Request, file: UploadFile = File(...)):
        blob = await file.read(sheets.MAX_BYTES + 1)
        return write(request, lambda ctx: masters.upload_sub_heads(ctx, work_head_id, file.filename or "", blob))

    @app.put(PREFIX + "/sub-heads/{sub_head_id}")
    def labour_sub_head_update(sub_head_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: masters.update_sub_head(ctx, sub_head_id, data))

    @app.get(PREFIX + "/labour-categories")
    def labour_categories(request: Request):
        return read(request, masters.labour_categories)

    @app.post(PREFIX + "/labour-categories")
    def labour_category_add(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: masters.save_labour_category(ctx, data))

    @app.put(PREFIX + "/labour-categories/{category_id}")
    def labour_category_update(category_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: masters.save_labour_category(ctx, data, category_id))

    @app.get(PREFIX + "/settings")
    def labour_settings(request: Request):
        return read(request, masters.settings)

    @app.put(PREFIX + "/settings")
    def labour_settings_update(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: masters.update_settings(ctx, data))

    # ------------------------------------------------------------------ vendors
    @app.get(PREFIX + "/vendors")
    def labour_vendors(request: Request):
        return read(request, vendors.list_vendors)

    @app.get(PREFIX + "/vendors/pick")
    def labour_vendor_pick(request: Request):
        return read(request, vendors.pick_list)

    @app.get(PREFIX + "/vendors/{vendor_id}")
    def labour_vendor(vendor_id: str, request: Request):
        return read(request, lambda ctx: vendors.get_vendor(ctx, vendor_id))

    @app.post(PREFIX + "/vendors")
    def labour_vendor_add(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: vendors.create_vendor(ctx, data))

    @app.put(PREFIX + "/vendors/{vendor_id}")
    def labour_vendor_update(vendor_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: vendors.update_vendor(ctx, vendor_id, data))

    # ------------------------------------------------------------------ work orders
    @app.get(PREFIX + "/work-orders")
    def labour_work_orders(request: Request):
        return read(request, work_orders.list_work_orders)

    @app.get(PREFIX + "/work-orders/options/{site_id}")
    def labour_work_order_options(site_id: str, request: Request):
        return read(request, lambda ctx: work_orders.form_options(ctx, site_id))

    @app.get(PREFIX + "/work-orders/{wo_id}")
    def labour_work_order(wo_id: str, request: Request):
        return read(request, lambda ctx: work_orders.get_work_order(ctx, wo_id))

    @app.post(PREFIX + "/work-orders")
    def labour_work_order_create(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: work_orders.create_draft(ctx, data))

    @app.put(PREFIX + "/work-orders/{wo_id}")
    def labour_work_order_update(wo_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: work_orders.update_draft(ctx, wo_id, data))

    @app.delete(PREFIX + "/work-orders/{wo_id}")
    def labour_work_order_delete(wo_id: str, request: Request):
        return write(request, lambda ctx: work_orders.delete_draft(ctx, wo_id))

    wo_actions = {
        "submit": lambda ctx, wo_id, d: work_orders.submit(ctx, wo_id),
        "approve": lambda ctx, wo_id, d: work_orders.approve(ctx, wo_id, d.get("remarks")),
        "return": lambda ctx, wo_id, d: work_orders.send_back(ctx, wo_id, d.get("remarks")),
        "take-over": lambda ctx, wo_id, d: work_orders.take_over(ctx, wo_id, d.get("remarks")),
        "cancel": lambda ctx, wo_id, d: work_orders.cancel(ctx, wo_id, d.get("remarks")),
        "attach-provisional": lambda ctx, wo_id, d: attendance.attach_provisional(ctx, wo_id),
        "revision-submit": lambda ctx, wo_id, d: wo_revisions.submit(ctx, wo_id),
        "revision-approve": lambda ctx, wo_id, d: wo_revisions.approve(ctx, wo_id, d.get("remarks")),
        "revision-return": lambda ctx, wo_id, d: wo_revisions.send_back(ctx, wo_id, d.get("remarks")),
        "revision-discard": lambda ctx, wo_id, d: wo_revisions.discard(ctx, wo_id),
        "weekly-billing": lambda ctx, wo_id, d: weekly.set_weekly(ctx, wo_id, d),
    }

    @app.post(PREFIX + "/work-orders/{wo_id}/{action}")
    def labour_work_order_action(wo_id: str, action: str, request: Request, data: dict = Body(default={})):
        act = wo_actions.get(action)
        if not act:
            raise NotFound("Unknown action")
        return write(request, lambda ctx: act(ctx, wo_id, data))

    @app.get(PREFIX + "/work-orders/{wo_id}/money")
    def labour_work_order_money(wo_id: str, request: Request):
        return read(request, lambda ctx: tally.work_order_money(ctx, wo_id))

    @app.get(PREFIX + "/work-orders/{wo_id}/weekly")
    def labour_work_order_weekly(wo_id: str, request: Request):
        return read(request, lambda ctx: weekly.statement(ctx, wo_id))

    @app.put(PREFIX + "/work-orders/{wo_id}/revision")
    def labour_work_order_revision(wo_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: wo_revisions.save_draft(ctx, wo_id, data))

    @app.put(PREFIX + "/work-orders/{wo_id}/engineers")
    def labour_work_order_engineers(wo_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: work_orders.set_engineers(ctx, wo_id, data))

    @app.get(PREFIX + "/work-orders/{wo_id}/pdf")
    def labour_work_order_pdf(wo_id: str, request: Request, download: int = 0):
        blob, name = read(request, lambda ctx: pdf.work_order_pdf(ctx, wo_id))
        return Response(content=blob, media_type="application/pdf", headers={
            "Content-Disposition": '%s; filename="%s.pdf"' % ("attachment" if download else "inline", name), "Cache-Control": "no-store"})

    # ------------------------------------------------------------------ daily labour entry
    DAY = PREFIX + "/projects/{site_id}/days/{day}"

    @app.get(DAY + "/my")
    def labour_my_day(site_id: str, day: str, request: Request, engineer_id: str = ""):
        return read(request, lambda ctx: attendance.my_day(ctx, site_id, day, engineer_id or None))

    @app.put(PREFIX + "/entries")
    def labour_entry_save(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: attendance.save_entry(ctx, data))

    @app.post(PREFIX + "/entries/provisional")
    def labour_entry_provisional(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: attendance.save_provisional(ctx, data))

    @app.delete(PREFIX + "/entries/{entry_id}")
    def labour_entry_delete(entry_id: str, request: Request):
        return write(request, lambda ctx: attendance.delete_provisional(ctx, entry_id))

    @app.post(DAY + "/no-work")
    def labour_no_work(site_id: str, day: str, request: Request, data: dict = Body(default={})):
        return write(request, lambda ctx: attendance.set_no_work(ctx, site_id, day, data))

    @app.get(DAY + "/board")
    def labour_board(site_id: str, day: str, request: Request):
        return read(request, lambda ctx: attendance.board(ctx, site_id, day))

    @app.post(DAY + "/remind")
    def labour_remind(site_id: str, day: str, request: Request, data: dict = Body(default={})):
        return write(request, lambda ctx: attendance.remind(ctx, site_id, day, data))

    @app.post(DAY + "/mark-absent")
    def labour_mark_absent(site_id: str, day: str, request: Request, data: dict = Body(default={})):
        return write(request, lambda ctx: attendance.mark_absent(ctx, site_id, day, data))

    # ------------------------------------------------------------------ the DLR: confirming, revising, the report
    @app.get(DAY + "/dlr")
    def labour_dlr(site_id: str, day: str, request: Request):
        return read(request, lambda ctx: dlr.day_view(ctx, site_id, day))

    @app.post(DAY + "/confirm")
    def labour_dlr_confirm(site_id: str, day: str, request: Request, data: dict = Body(default={})):
        return write(request, lambda ctx: dlr.confirm(ctx, site_id, day, data))

    @app.post(DAY + "/unconfirm")
    def labour_dlr_unconfirm(site_id: str, day: str, request: Request):
        return write(request, lambda ctx: dlr.unconfirm(ctx, site_id, day))

    @app.post(PREFIX + "/entries/{entry_id}/return")
    def labour_entry_return(entry_id: str, request: Request, data: dict = Body(default={})):
        return write(request, lambda ctx: dlr.return_entry(ctx, entry_id, data))

    @app.post(PREFIX + "/revisions")
    def labour_revision_request(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: dlr.request_revision(ctx, data))

    @app.post(PREFIX + "/revisions/{revision_id}/{decision}")
    def labour_revision_decide(revision_id: str, decision: str, request: Request, data: dict = Body(default={})):
        if decision not in ("approve", "return"):
            raise NotFound("Unknown action")
        return write(request, lambda ctx: dlr.decide_revision(ctx, revision_id, decision == "approve", data.get("remarks")))

    @app.get(DAY + "/dlr/pdf")
    def labour_dlr_pdf(site_id: str, day: str, request: Request, download: int = 0):
        blob, name = read(request, lambda ctx: pdf.dlr_pdf(ctx, site_id, day))
        return Response(content=blob, media_type="application/pdf", headers={
            "Content-Disposition": '%s; filename="%s.pdf"' % ("attachment" if download else "inline", name), "Cache-Control": "no-store"})

    # ------------------------------------------------------------------ the DLR register
    @app.get(PREFIX + "/dlr/waiting")
    def labour_dlr_waiting(request: Request):
        return read(request, dlr.waiting)

    @app.get(PREFIX + "/dlr/projects")
    def labour_dlr_projects(request: Request, day: str = ""):
        return read(request, lambda ctx: reg.all_projects(ctx, day))

    @app.get(PREFIX + "/dlr/missing")
    def labour_dlr_missing(request: Request):
        return read(request, reg.missing)

    @app.get(PREFIX + "/projects/{site_id}/dlr/calendar")
    def labour_dlr_calendar(site_id: str, request: Request, month: str = ""):
        return read(request, lambda ctx: reg.calendar(ctx, site_id, month))

    @app.get(PREFIX + "/projects/{site_id}/dlr/register")
    def labour_dlr_register(site_id: str, request: Request, month: str = ""):
        blob, name = read(request, lambda ctx: reg.monthly_xlsx(ctx, site_id, month))
        return Response(content=blob, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={
            "Content-Disposition": 'attachment; filename="%s.xlsx"' % name, "Cache-Control": "no-store"})

    # ------------------------------------------------------------------ weekly payment lists and advances
    @app.get(PREFIX + "/payments")
    def labour_payments(request: Request):
        return read(request, payments.list_lists)

    @app.get(PREFIX + "/payments/preview/{site_id}")
    def labour_payment_preview(site_id: str, request: Request):
        return read(request, lambda ctx: payments.preview(ctx, site_id))

    @app.post(PREFIX + "/payments")
    def labour_payment_generate(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: payments.generate(ctx, data))

    @app.get(PREFIX + "/payments/{list_id}")
    def labour_payment_list(list_id: str, request: Request):
        return read(request, lambda ctx: payments.get_list(ctx, list_id))

    @app.delete(PREFIX + "/payments/{list_id}")
    def labour_payment_discard(list_id: str, request: Request):
        return write(request, lambda ctx: payments.discard(ctx, list_id))

    pay_actions = {
        "regenerate": lambda ctx, i, d: payments.regenerate(ctx, i),
        "pm-approve": lambda ctx, i, d: payments.pm_approve(ctx, i, d.get("remarks")),
        "approve": lambda ctx, i, d: payments.final_approve(ctx, i, d.get("remarks")),
        "return": lambda ctx, i, d: payments.send_back(ctx, i, d.get("remarks")),
    }

    @app.post(PREFIX + "/payments/{list_id}/{action}")
    def labour_payment_action(list_id: str, action: str, request: Request, data: dict = Body(default={})):
        act = pay_actions.get(action)
        if not act:
            raise NotFound("Unknown action")
        return write(request, lambda ctx: act(ctx, list_id, data))

    @app.put(PREFIX + "/payment-rows/{row_id}")
    def labour_payment_row(row_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: payments.update_row(ctx, row_id, data))

    @app.get(PREFIX + "/payments/{list_id}/pdf")
    def labour_payment_pdf(list_id: str, request: Request, download: int = 0):
        blob, name = read(request, lambda ctx: pdf.payment_list_pdf(ctx, list_id))
        return Response(content=blob, media_type="application/pdf", headers={
            "Content-Disposition": '%s; filename="%s.pdf"' % ("attachment" if download else "inline", name), "Cache-Control": "no-store"})

    @app.get(PREFIX + "/payments/{list_id}/excel")
    def labour_payment_excel(list_id: str, request: Request):
        blob, name = read(request, lambda ctx: pdf.payment_list_xlsx(ctx, list_id))
        return Response(content=blob, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={
            "Content-Disposition": 'attachment; filename="%s.xlsx"' % name, "Cache-Control": "no-store"})

    @app.get(PREFIX + "/work-orders/{wo_id}/advances")
    def labour_advance_ledger(wo_id: str, request: Request):
        return read(request, lambda ctx: payments.ledger(ctx, wo_id))

    @app.post(PREFIX + "/advances")
    def labour_advance_request(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: payments.request_advance(ctx, data))

    @app.post(PREFIX + "/advances/{advance_id}/{action}")
    def labour_advance_action(advance_id: str, action: str, request: Request, data: dict = Body(default={})):
        if action not in ("approve", "reject", "paid", "cancel"):
            raise NotFound("Unknown action")
        if action == "cancel":
            return write(request, lambda ctx: payments.cancel_advance(ctx, advance_id, data.get("remarks")))
        if action == "paid":
            return write(request, lambda ctx: payments.mark_paid(ctx, advance_id, data))
        return write(request, lambda ctx: payments.decide_advance(ctx, advance_id, action == "approve", data.get("remarks")))

    # ------------------------------------------------------------------ RA bills and security deposit
    @app.get(PREFIX + "/bills")
    def labour_bills(request: Request):
        return read(request, bills.list_bills)

    @app.post(PREFIX + "/bills")
    def labour_bill_create(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: bills.create(ctx, data))

    @app.get(PREFIX + "/work-orders/{wo_id}/bills")
    def labour_work_order_bills(wo_id: str, request: Request):
        return read(request, lambda ctx: bills.for_work_order(ctx, wo_id))

    @app.get(PREFIX + "/bills/{bill_id}")
    def labour_bill(bill_id: str, request: Request):
        return read(request, lambda ctx: bills.get_bill(ctx, bill_id))

    @app.put(PREFIX + "/bills/{bill_id}")
    def labour_bill_update(bill_id: str, request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: bills.update(ctx, bill_id, data))

    @app.delete(PREFIX + "/bills/{bill_id}")
    def labour_bill_delete(bill_id: str, request: Request):
        return write(request, lambda ctx: bills.delete_draft(ctx, bill_id))

    bill_actions = {
        "submit": lambda ctx, i, d: bills.submit(ctx, i),
        "certify": lambda ctx, i, d: bills.certify(ctx, i),
        "approve": lambda ctx, i, d: bills.approve(ctx, i),
        "return": lambda ctx, i, d: bills.send_back(ctx, i, d.get("remarks")),
        "paid": lambda ctx, i, d: bills.mark_paid(ctx, i, d),
    }

    @app.post(PREFIX + "/bills/{bill_id}/{action}")
    def labour_bill_action(bill_id: str, action: str, request: Request, data: dict = Body(default={})):
        act = bill_actions.get(action)
        if not act:
            raise NotFound("Unknown action")
        return write(request, lambda ctx: act(ctx, bill_id, data))

    @app.post(PREFIX + "/bills/{bill_id}/sheets/upload")
    async def labour_bill_sheet_upload(bill_id: str, request: Request, file: UploadFile = File(...), title: str = ""):
        blob = await file.read(bills.MAX_SHEET + 1)
        return write(request, lambda ctx: bills.add_sheet(ctx, bill_id, title, file.filename or "", blob))

    @app.get(PREFIX + "/bill-sheets/{sheet_id}/file")
    def labour_bill_sheet_file(sheet_id: str, request: Request):
        blob, name = read(request, lambda ctx: bills.sheet_file(ctx, sheet_id))
        safe = "".join(ch if ch.isalnum() or ch in "._- " else "_" for ch in name) or "sheet"
        return Response(content=blob, media_type="application/octet-stream", headers={"Content-Disposition": 'attachment; filename="%s"' % safe, "Cache-Control": "no-store"})

    @app.get(PREFIX + "/bills/{bill_id}/pdf")
    def labour_bill_pdf(bill_id: str, request: Request, download: int = 0):
        blob, name = read(request, lambda ctx: pdf.bill_pdf(ctx, bill_id))
        return Response(content=blob, media_type="application/pdf", headers={
            "Content-Disposition": '%s; filename="%s.pdf"' % ("attachment" if download else "inline", name), "Cache-Control": "no-store"})

    @app.post(PREFIX + "/sd-releases")
    def labour_sd_release_request(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: bills.request_release(ctx, data))

    @app.post(PREFIX + "/sd-releases/{release_id}/{action}")
    def labour_sd_release_action(release_id: str, action: str, request: Request, data: dict = Body(default={})):
        if action not in ("approve", "reject", "paid"):
            raise NotFound("Unknown action")
        if action == "paid":
            return write(request, lambda ctx: bills.mark_release_paid(ctx, release_id, data))
        return write(request, lambda ctx: bills.decide_release(ctx, release_id, action == "approve", data.get("remarks")))

    # ------------------------------------------------------------------ home screen
    @app.get(PREFIX + "/home")
    def labour_home(request: Request):
        return read(request, home.summary)

    # ------------------------------------------------------------------ payables queue and the Tally import
    XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    @app.get(PREFIX + "/payables")
    def labour_payables(request: Request):
        return read(request, tally.queue)

    @app.get(PREFIX + "/payables/export")
    def labour_payables_export(request: Request):
        blob, name = read(request, tally.queue_xlsx)
        return Response(content=blob, media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="%s.xlsx"' % name, "Cache-Control": "no-store"})

    @app.get(PREFIX + "/tally/template")
    def labour_tally_template(request: Request):
        blob, name = read(request, tally.template_xlsx)
        return Response(content=blob, media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="%s.xlsx"' % name, "Cache-Control": "no-store"})

    @app.get(PREFIX + "/tally")
    def labour_tally(request: Request):
        return read(request, tally.overview)

    @app.post(PREFIX + "/tally/preview")
    async def labour_tally_preview(request: Request, file: UploadFile = File(...)):
        blob = await file.read(tally.MAX_FILE + 1)
        # not `read`: the application remembers the answers of reads per address, and every file has the same address
        return write(request, lambda ctx: tally.preview(ctx, file.filename or "", blob))

    @app.post(PREFIX + "/tally/import")
    async def labour_tally_import(request: Request, file: UploadFile = File(...)):
        blob = await file.read(tally.MAX_FILE + 1)
        return write(request, lambda ctx: tally.confirm(ctx, file.filename or "", blob))

    @app.post(PREFIX + "/tally/manual")
    def labour_tally_manual(request: Request, data: dict = Body(...)):
        return write(request, lambda ctx: tally.manual(ctx, data))

    @app.post(PREFIX + "/tally/payments/{payment_id}/{action}")
    def labour_tally_payment(payment_id: str, action: str, request: Request, data: dict = Body(default={})):
        if action == "resolve":
            return write(request, lambda ctx: tally.resolve(ctx, payment_id, data))
        if action == "not-labour":
            return write(request, lambda ctx: tally.not_labour(ctx, payment_id, data.get("remarks")))
        if action == "reopen":
            return write(request, lambda ctx: tally.reopen(ctx, payment_id))
        raise NotFound("Unknown action")

    @app.post(PREFIX + "/tally/allocations/{allocation_id}/reverse")
    def labour_tally_reverse(allocation_id: str, request: Request, data: dict = Body(default={})):
        return write(request, lambda ctx: tally.reverse(ctx, allocation_id, data.get("remarks")))

    @app.post(PREFIX + "/tally/imports/{import_id}/rollback")
    def labour_tally_rollback(import_id: str, request: Request, data: dict = Body(default={})):
        return write(request, lambda ctx: tally.rollback(ctx, import_id, data.get("remarks")))

    # ------------------------------------------------------------------ timed notices (called by a scheduler, not by a person)
    def labour_cron(job: str, request: Request):
        """Answers only to a caller that sends the scheduler's secret (CRON_SECRET, which Vercel sends by itself, or
        MIS_CRON_SECRET). With no secret set on the server the endpoint does not exist."""
        secret = os.environ.get("MIS_CRON_SECRET") or os.environ.get("CRON_SECRET") or ""
        given = request.headers.get("authorization") or ""
        if not secret or job not in reminders.JOBS or not hmac.compare_digest(given.encode("utf-8", "replace"), ("Bearer " + secret).encode()):
            raise NotFound("Not found")
        conn = db.connect()
        try:
            with db.tx(conn):
                out = reminders.run(conn, job)
            out["whatsapp_sent"] = sum(whatsapp.send(phone, text) for phone, text in out.pop("messages", []))
            return out
        finally:
            conn.close()

    # Vercel's scheduler calls with GET; a person or another scheduler may use POST. One handler, two named routes.
    app.add_api_route(PREFIX + "/cron/{job}", labour_cron, methods=["GET"], name="labour_cron_get", operation_id="labour_cron_get")
    app.add_api_route(PREFIX + "/cron/{job}", labour_cron, methods=["POST"], name="labour_cron_post", operation_id="labour_cron_post")
