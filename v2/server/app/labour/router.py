"""Every labour endpoint, under /api/labour. Nothing else in the module knows about the web framework.

`register` is called once from app/main.py, which hands over its own `read` and `write` wrappers
(sign-in, one transaction per action, repeat-safe writes), so this module behaves like the rest of
the application without importing main.
"""
from __future__ import annotations

from fastapi import Body, FastAPI, File, Request, UploadFile

from . import masters, sheets, team, vendors

PREFIX = "/api/labour"


def register(app: FastAPI, read, write) -> None:
    # ------------------------------------------------------------------ module and team
    @app.get(PREFIX + "/status")
    def labour_status(request: Request):
        return read(request, team.status)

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
