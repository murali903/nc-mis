"""Every labour endpoint, under /api/labour. Nothing else in the module knows about the web framework.

`register` is called once from app/main.py, which hands over its own `read` and `write` wrappers
(sign-in, one transaction per action, repeat-safe writes), so this module behaves like the rest of
the application without importing main.
"""
from __future__ import annotations

from fastapi import Body, FastAPI, Request

from . import team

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
