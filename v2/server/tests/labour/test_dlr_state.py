"""What may be done to a project-day of labour entry, with no database."""
import datetime as dt
import unittest

from app.domain.model import RuleError
from app.labour.rules import dlr_state as ds

T = dt.date(2026, 12, 20)
ago = lambda n: T - dt.timedelta(days=n)


class DayState(unittest.TestCase):
    def test_what_a_day_looks_like(self):
        self.assertEqual(ds.shown_status(None, False), ds.NOT_ENTERED)
        self.assertEqual(ds.shown_status(ds.OPEN, False), ds.NOT_ENTERED)
        self.assertEqual(ds.shown_status(ds.OPEN, True), ds.AWAITING)
        self.assertEqual(ds.shown_status(ds.APPROVED, True), ds.APPROVED)
        self.assertEqual(ds.shown_status(ds.APPROVED, True, revision_pending=True), ds.REVISION_PENDING)
        self.assertEqual(ds.shown_status(ds.NO_WORK, False), ds.NO_WORK)
        self.assertEqual((ds.status_name(ds.APPROVED), ds.status_name(ds.APPROVED, 2), ds.status_name(ds.AWAITING, 1)), ("Approved", "Approved, R2", "Awaiting confirmation"))

    def test_today_and_two_days_back_can_be_entered_not_older_not_tomorrow(self):
        for n in (0, 1, 2):
            ds.check_date(ago(n), T, 2, day_exists=False)
        with self.assertRaises(RuleError):
            ds.check_date(ago(3), T, 2, day_exists=False)
        with self.assertRaises(RuleError):
            ds.check_date(ago(-1), T, 2, day_exists=True)

    def test_a_day_already_started_stays_open_however_old(self):
        ds.check_date(ago(10), T, 2, day_exists=True)

    def test_no_back_dating_at_all_when_the_setting_is_zero(self):
        ds.check_date(T, T, 0, False)
        with self.assertRaises(RuleError):
            ds.check_date(ago(1), T, 0, False)

    def test_an_entry_is_changed_freely_only_while_open_and_unconfirmed(self):
        ds.check_can_enter(None, False)
        ds.check_can_enter(ds.OPEN, False)
        for status, confirmed in ((ds.OPEN, True), (ds.APPROVED, False), (ds.APPROVED, True), (ds.NO_WORK, False)):
            with self.assertRaises(RuleError, msg=(status, confirmed)):
                ds.check_can_enter(status, confirmed)

    def test_no_work_only_before_anything_is_entered_or_approved(self):
        ds.check_can_mark_no_work(None, False)
        ds.check_can_mark_no_work(ds.OPEN, False)
        ds.check_can_mark_no_work(ds.NO_WORK, False)
        with self.assertRaises(RuleError):
            ds.check_can_mark_no_work(ds.OPEN, True)
        with self.assertRaises(RuleError):
            ds.check_can_mark_no_work(ds.APPROVED, False)

    def test_missing_assignments(self):
        assigned = [("wo1", "se1"), ("wo1", "se2"), ("wo2", "se1")]
        self.assertEqual(ds.missing(assigned, [("wo1", "se1")]), [("wo1", "se2"), ("wo2", "se1")])
        self.assertEqual(ds.missing(assigned, assigned), [])

    def test_a_day_is_revised_at_most_twice_and_only_once_approved(self):
        ds.check_can_revise(ds.APPROVED, 0, False, False)
        ds.check_can_revise(ds.APPROVED, 1, False, False)
        for args in ((ds.OPEN, 0, False, False), (ds.APPROVED, 2, False, False), (ds.APPROVED, 0, True, False), (ds.APPROVED, 0, False, True), (ds.NO_WORK, 0, False, False)):
            with self.assertRaises(RuleError, msg=args):
                ds.check_can_revise(*args)


if __name__ == "__main__":
    unittest.main()
