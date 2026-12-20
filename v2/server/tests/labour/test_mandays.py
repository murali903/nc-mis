"""Man-day arithmetic."""
import unittest
from decimal import Decimal

from app.labour.rules import mandays as md


class ManDays(unittest.TestCase):
    def test_a_half_day_is_half_a_man_day(self):
        self.assertEqual(md.man_days(5, 0), Decimal("5"))
        self.assertEqual(md.man_days(5, 3), Decimal("6.5"))
        self.assertEqual(md.man_days(0, 1), Decimal("0.5"))
        self.assertEqual(md.man_days(None, None), Decimal("0"))

    def test_prw_and_nmr_are_counted_apart(self):
        t = md.line_totals({"prw_full": 8, "prw_half": 2, "nmr_full": 3, "nmr_half": 1, "nmr_ot_hours": "4.5"})
        self.assertEqual((t["prw"], t["nmr"], t["total"], t["ot_hours"], t["headcount"]), (Decimal("9"), Decimal("3.5"), Decimal("12.5"), Decimal("4.5"), 14))

    def test_totals_over_lines(self):
        t = md.totals([{"prw_full": 5}, {"prw_full": 2, "prw_half": 1}, {"nmr_full": 15}, {"nmr_full": 5, "nmr_ot_hours": 6}])
        self.assertEqual((t["prw"], t["nmr"], t["total"], t["ot_hours"], t["headcount"]), (Decimal("7.5"), Decimal("20"), Decimal("27.5"), Decimal("6"), 28))
        self.assertEqual(md.totals([])["total"], Decimal("0"))

    def test_the_prd_week(self):
        # 9 workers for 6 days is 54 man-days: the example in section 7 of the requirements
        self.assertEqual(md.totals([{"prw_full": 9}] * 6)["total"], Decimal("54"))

    def test_an_empty_line_records_nobody(self):
        self.assertFalse(md.has_any({"prw_full": 0, "nmr_half": 0}))
        self.assertTrue(md.has_any({"prw_half": 1}))
        self.assertTrue(md.has_any({"nmr_ot_hours": 2}))


if __name__ == "__main__":
    unittest.main()
