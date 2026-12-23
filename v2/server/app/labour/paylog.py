"""The register of payments made to labour vendors, and which payable each one paid.

Two tables (migration 0008): `lb_tally_payments`, one row per payment, and `lb_tally_allocations`, one
row per payable it paid. A payment comes from a Tally import, from the "key one payment" form, or from
the older "Record payment" buttons on an advance, a bill or an SD release (source "screen").

This file only writes and reads those two tables. It knows nothing about bills or advances, so the
modules that do (payments.py, bills.py, tally.py) can all use it without importing each other.
"""
from __future__ import annotations

from decimal import Decimal

from .. import core, db
from ..core import Ctx
from . import inputs

ADVANCE, BILL, SD_RELEASE = "advance", "bill", "sd_release"
MATCHED, REVIEW, NOT_LABOUR, ROLLED_BACK = "matched", "review", "not_labour", "rolled_back"
STATUS_NAMES = {MATCHED: "Matched", REVIEW: "Needs review", NOT_LABOUR: "Not a labour payment", ROLLED_BACK: "Rolled back"}


def record(ctx: Ctx, *, vendor_id: str, pay_date: str, amount: Decimal, source: str, site_id=None, project_code=None, import_id=None, row_no=None,
           voucher_no=None, ledger_name=None, mis_reference=None, bank_reference=None, narration=None, status: str = REVIEW, review_note=None) -> str:
    pid = db.new_id()
    ctx.conn.execute("""INSERT INTO lb_tally_payments(id, company_id, import_id, source, row_no, pay_date, voucher_no, ledger_name, amount, project_code, site_id, vendor_id,
                                                      mis_reference, bank_reference, narration, status, review_note, created_by, created_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (pid, ctx.company_id, import_id, source, row_no, pay_date, voucher_no, ledger_name, inputs.db_num(amount), project_code, site_id, vendor_id,
                      mis_reference, bank_reference, narration, status, review_note, ctx.id, core.now()))
    return pid


def allocate(ctx: Ctx, payment_id: str, kind: str, target_id: str, amount: Decimal) -> str:
    aid = db.new_id()
    ctx.conn.execute("INSERT INTO lb_tally_allocations(id, payment_id, kind, target_id, amount, created_by, created_at) VALUES (?,?,?,?,?,?,?)",
                     (aid, payment_id, kind, target_id, inputs.db_num(amount), ctx.id, core.now()))
    return aid


def allocated(ctx: Ctx, payment_id: str) -> Decimal:
    """How much of a payment is allocated and not reversed."""
    r = db.row(ctx.conn, "SELECT COALESCE(SUM(amount), 0) s FROM lb_tally_allocations WHERE payment_id=? AND reversed_at IS NULL", (payment_id,))
    return Decimal(str(r["s"] or 0))


def screen_payment(ctx: Ctx, kind: str, target: dict, reference: str, amount: Decimal, pay_date: str, pay_ref: str) -> None:
    """Called when Accounts uses a "Record payment" button: the payment goes into the same register an import writes to."""
    v = db.row(ctx.conn, "SELECT name, tally_ledger_name FROM lb_vendors WHERE id=?", (target["vendor_id"],))
    site = db.row(ctx.conn, "SELECT code FROM sites WHERE id=?", (target["site_id"],))
    pid = record(ctx, vendor_id=target["vendor_id"], pay_date=pay_date, amount=amount, source="screen", site_id=target["site_id"], project_code=site["code"] if site else None,
                 ledger_name=(v["tally_ledger_name"] or v["name"]) if v else None, mis_reference=reference, bank_reference=pay_ref, status=MATCHED)
    allocate(ctx, pid, kind, target["id"], amount)
