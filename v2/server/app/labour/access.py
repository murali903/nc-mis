"""Who the caller is in the labour module, and the checks every endpoint goes through.

`load` reads the caller's standing from the labour tables; `need` refuses an action; `without_money`
is the one place money is removed from what a Site Engineer is sent. The rules themselves are in
rules/scope.py.
"""
from __future__ import annotations

from typing import Optional

from .. import db
from ..core import Ctx, Forbidden, NotFound
from ..domain import model
from . import schema
from .rules import scope
from .rules.scope import Access


class NotInstalled(NotFound):
    """The labour tables are not on this database yet (the migrations have not been run).

    Answered as 404: on such a database the module does not exist."""


def require_installed(conn) -> None:
    if not schema.installed(conn):
        raise NotInstalled("The labour module is not set up on this database yet")


def installed_only(fn):
    """Wraps a use-case so it answers "not set up" before touching any labour table.

    Every endpoint except `status` goes through this (see router.py): on a database without the
    module's tables a use-case would otherwise fail with a server error."""
    def guarded(ctx: Ctx):
        require_installed(ctx.conn)
        return fn(ctx)
    return guarded


def load(ctx: Ctx) -> Access:
    """The caller's standing. Inactive assignments and assignments to inactive people do not count."""
    require_installed(ctx.conn)
    return for_member(ctx, ctx.id)


def for_member(ctx: Ctx, member_id: str) -> Access:
    m = ctx.members.get(member_id)
    if m is None or not m.active:
        return Access(member_id)
    conn = ctx.conn
    globals_ = frozenset(r["role"] for r in db.rows(conn, "SELECT role FROM lb_global_roles WHERE member_id=?", (member_id,)))
    projects = {r["site_id"]: r["role"] for r in db.rows(
        conn, "SELECT site_id, role FROM lb_project_members WHERE member_id=? AND active=1", (member_id,))}
    return Access(member_id, is_admin=m.can(model.ADMIN), global_roles=globals_, project_roles=projects)


def need(access: Access, action: str, site_id: Optional[str] = None, what: str = "do this") -> None:
    """Refuses unless the caller may take this action. A project the caller cannot see does not exist for them."""
    if not access.any:
        raise Forbidden("You have no role in the labour module. Ask the administrator.")
    if site_id is not None and not access.sees_project(site_id):
        raise NotFound("Project not found")
    if not access.can(action, site_id):
        raise Forbidden("Your role is not allowed to %s" % what)


# Keys that carry a rupee value or a rate. Anything added to a response under one of these names is
# removed for a caller who must not see money, however deep it sits.
MONEY_KEYS = frozenset({
    "rate", "amount", "value", "total", "subtotal", "wo_value", "weekly_advance_per_person", "sd_pct",
    "tds_rate", "gst_rate", "wo_limit", "wo_unlimited", "budget", "recommended_amount", "actual_amount",
    "advance_outstanding", "paid_to_date", "net_payable", "rate_per_person", "paid_amount", "recovered_amount", "committed", "list_total",
    "debit_amount", "gross_amount", "gst_amount", "recovery_amount", "recovery_asked", "sd_amount", "tds_amount", "sd_held", "sd_released", "sd_outstanding",
    "payables_total", "week_total", "matched_amount", "review_amount", "unallocated", "advance_total", "bill_total", "paid_total", "unpaid_total", "billed_total", "to_pay",
})
BANK_KEYS = frozenset({"bank_account_name", "bank_account_no", "bank_ifsc", "bank_name"})


def _without(payload, keys: frozenset):
    if isinstance(payload, dict):
        return {k: _without(v, keys) for k, v in payload.items() if k not in keys}
    if isinstance(payload, (list, tuple)):
        return [_without(v, keys) for v in payload]
    return payload


def without_money(payload):
    """A copy with every money and bank field removed, at any depth."""
    return _without(payload, MONEY_KEYS | BANK_KEYS)


def shaped(access: Access, payload, site_id: Optional[str] = None):
    """What this caller may be sent: money removed for site engineers, bank details for all but Accounts and the Managing Partner."""
    if not access.sees_money(site_id):
        return without_money(payload)
    if not access.sees_bank_details():
        return _without(payload, BANK_KEYS)
    return payload
