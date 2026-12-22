"""Work order statuses, expiry, item rules and amounts, with no database."""
import datetime as dt
import unittest
from decimal import Decimal

from app.domain.model import RuleError
from app.labour.rules import wo_state as ws

D = dt.date


def item(basis, ref, qty=10, rate=100):
    return {"basis": basis, "sub_head_id": ref if basis == ws.PRW else None, "labour_category_id": None if basis == ws.PRW else ref, "quantity": qty, "rate": rate}


class WorkOrderState(unittest.TestCase):
    def test_expiry_is_the_last_valid_day(self):
        self.assertEqual(ws.expiry_date(D(2026, 12, 1), 6), D(2027, 5, 31))
        self.assertEqual(ws.expiry_date(D(2026, 12, 15), 1), D(2027, 1, 14))
        self.assertEqual(ws.expiry_date(D(2026, 8, 31), 6), D(2027, 2, 27))       # February has no 31st
        self.assertEqual(ws.expiry_date(D(2027, 1, 31), 13), D(2028, 2, 28))      # leap year: 29 Feb, less a day

    def test_active_past_validity_shows_as_expired_and_nothing_else_does(self):
        self.assertEqual(ws.shown_status(ws.ACTIVE, D(2027, 5, 31), D(2027, 5, 31)), ws.ACTIVE)
        self.assertEqual(ws.shown_status(ws.ACTIVE, D(2027, 5, 31), D(2027, 6, 1)), ws.EXPIRED)
        for status in (ws.DRAFT, ws.PENDING, ws.CLOSED, ws.CANCELLED):
            self.assertEqual(ws.shown_status(status, D(2020, 1, 1), D(2027, 6, 1)), status)
        self.assertEqual(ws.days_to_expiry(D(2027, 5, 31), D(2027, 5, 1)), 30)

    def test_amounts_are_exact_to_the_paisa(self):
        self.assertEqual(ws.amount("12.345", "99.99"), Decimal("1234.38"))
        self.assertEqual(ws.amount(0.1, 0.2), Decimal("0.02"))
        self.assertEqual(ws.amount("500.5", "310.25"), Decimal("155280.13"))      # 155280.125: half a paisa rounds up
        self.assertEqual(ws.total([{"quantity": 500, "rate": 310}, {"quantity": "100", "rate": "950"}]), Decimal("250000.00"))
        self.assertEqual(ws.total([]), Decimal("0.00"))

    def test_item_rules(self):
        ws.check_items([item(ws.PRW, "s1"), item(ws.PRW, "s2"), item(ws.NMR, "c1"), item(ws.NMR_OT, "c1"), item(ws.NMR, "c2")])
        bad = [
            [],                                                                    # nothing at all
            [item(ws.PRW, "s1", qty=0)], [item(ws.PRW, "s1", rate=0)],             # zero quantity or rate
            [item(ws.PRW, "s1"), item(ws.PRW, "s1")],                              # a sub-head twice
            [item(ws.NMR, "c1"), item(ws.NMR, "c1")],                              # a category twice
            [item(ws.NMR, "c1"), item(ws.NMR_OT, "c1"), item(ws.NMR_OT, "c1")],    # overtime twice
            [item(ws.NMR_OT, "c1")],                                               # overtime with no manpower item
            [item(ws.NMR, "c1"), item(ws.NMR_OT, "c2")],
        ]
        for items in bad:
            with self.assertRaises(RuleError, msg=items):
                ws.check_items(items)

    def test_only_a_draft_is_edited_or_submitted(self):
        self.assertTrue(ws.can_edit(ws.DRAFT))
        for status in (ws.PENDING, ws.ACTIVE, ws.CLOSED, ws.CANCELLED):
            self.assertFalse(ws.can_edit(status), status)
            with self.assertRaises(RuleError, msg=status):
                ws.check_can_submit(status)
        ws.check_can_submit(ws.DRAFT)

    def test_only_a_pending_one_is_decided(self):
        ws.check_can_decide(ws.PENDING)
        for status in (ws.DRAFT, ws.ACTIVE, ws.CLOSED, ws.CANCELLED):
            with self.assertRaises(RuleError, msg=status):
                ws.check_can_decide(status)

    def test_cancel_rules(self):
        ws.check_can_cancel(ws.DRAFT, has_number=True, has_records=False)
        ws.check_can_cancel(ws.PENDING, True, False)
        ws.check_can_cancel(ws.ACTIVE, True, False)
        for status, numbered, records in ((ws.DRAFT, False, False), (ws.ACTIVE, True, True), (ws.CLOSED, True, False), (ws.CANCELLED, True, False)):
            with self.assertRaises(RuleError, msg=status):
                ws.check_can_cancel(status, numbered, records)

    def test_engineers_can_be_assigned_until_it_is_closed_or_cancelled(self):
        self.assertEqual([s for s in (ws.DRAFT, ws.PENDING, ws.ACTIVE, ws.CLOSED, ws.CANCELLED) if ws.can_assign_engineers(s)], [ws.DRAFT, ws.PENDING, ws.ACTIVE])


if __name__ == "__main__":
    unittest.main()
