"""Who decides a work order: the reporting line and work order limits, with no database."""
import unittest
from decimal import Decimal

from app.domain.model import Member, RuleError
from app.labour.rules import routing

INF = Decimal("Infinity")


def people(*rows) -> dict:
    return {i: Member(id=i, company_id="c", name=i.upper(), role="x", reports_to=boss, active=active) for i, boss, active in rows}


LINE = people(("md", None, True), ("ops", "md", True), ("pm", "ops", True), ("qs", "pm", True))
LIMITS = {"md": INF, "ops": Decimal("1000000"), "pm": Decimal("200000")}


class Routing(unittest.TestCase):
    def test_within_own_limit_is_direct(self):
        r = routing.route("pm", Decimal("200000"), LINE, LIMITS)
        self.assertTrue(r.direct)
        self.assertIsNone(r.approver)

    def test_one_rupee_over_goes_to_the_next_person_who_covers_it(self):
        r = routing.route("pm", Decimal("200000.01"), LINE, LIMITS)
        self.assertFalse(r.direct)
        self.assertEqual(r.approver.id, "ops")

    def test_people_whose_limit_is_too_small_are_passed_over(self):
        r = routing.route("pm", Decimal("2500000"), LINE, LIMITS)
        self.assertEqual((r.approver.id, [m.id for m in r.skipped]), ("md", ["ops"]))

    def test_someone_with_no_limit_never_decides(self):
        r = routing.route("qs", Decimal("100"), LINE, LIMITS)
        self.assertEqual((r.direct, r.approver.id), (False, "pm"))
        self.assertFalse(routing.covers(None, Decimal("0.01")))

    def test_no_row_means_no_authority_not_unlimited(self):
        r = routing.route("pm", Decimal("100"), LINE, {"md": INF})
        self.assertEqual((r.direct, r.approver.id, [m.id for m in r.skipped]), (False, "md", ["ops"]))

    def test_inactive_boss_is_skipped(self):
        line = people(("md", None, True), ("ops", "md", False), ("pm", "ops", True))
        self.assertEqual(routing.route("pm", Decimal("500000"), line, LIMITS).approver.id, "md")

    def test_nobody_with_authority_is_an_error_with_a_way_out(self):
        with self.assertRaises(RuleError) as e:
            routing.route("pm", Decimal("500000"), LINE, {"pm": Decimal("100")})
        self.assertIn("administrator", str(e.exception))

    def test_zero_value_is_refused(self):
        with self.assertRaises(RuleError):
            routing.route("pm", Decimal("0"), LINE, LIMITS)

    def test_only_the_person_it_waits_on_decides_and_only_within_their_limit(self):
        routing.can_decide("ops", "ops", Decimal("500000"), LIMITS)
        with self.assertRaises(RuleError):
            routing.can_decide("md", "ops", Decimal("500000"), LIMITS)
        with self.assertRaises(RuleError):
            routing.can_decide("ops", "ops", Decimal("5000000"), LIMITS)       # the limit was cut after it was sent

    def test_take_over_only_from_someone_below_and_within_limit(self):
        routing.can_take_over("md", "ops", Decimal("500000"), LINE, LIMITS)
        for who, waiting, value in (("pm", "ops", 500000), ("ops", "ops", 500000), ("ops", None, 500000), ("ops", "pm", 5000000)):
            with self.assertRaises(RuleError, msg=who):
                routing.can_take_over(who, waiting, Decimal(value), LINE, LIMITS)


if __name__ == "__main__":
    unittest.main()
