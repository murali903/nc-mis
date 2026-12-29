"""Revising an issued work order: what can change, who approves, what stays in force meanwhile,
the limits set by what is already billed, and the revision history."""
from decimal import Decimal

from app import db
from app.core import Forbidden, NotFound
from app.domain.model import RuleError
from app.labour import attendance as att, inbox, payments as pay, team, wo_revisions as rv
from app.labour import work_orders as wo

from .test_dlr import Case, day


class Revise(Case):
    """Mandal's work order CIF/WO/001: 100 sq m at Rs 300 and 50 Carpenter man-days at Rs 900 = Rs 75,000.
    The PM's limit is Rs 1 crore in the base case, so his revisions take effect at once unless a test lowers it."""

    def items(self, qty=100, rate=300, more=()):
        return [{"basis": "prw", "sub_head_id": self.sub, "quantity": qty, "rate": rate},
                {"basis": "nmr", "hours_per_day": 8, "labour_category_id": self.carp, "quantity": 50, "rate": 900}] + list(more)

    def limit(self, pm, ops=10000000):
        team.set_limit(self.as_("admin"), {"member_id": "pm", "wo_limit": pm})
        team.set_limit(self.as_("admin"), {"member_id": "ops", "wo_limit": ops})
        team.set_limit(self.as_("admin"), {"member_id": "md", "wo_unlimited": True})

    def test_old_version_stays_in_force_until_the_revision_is_approved(self):
        self.limit(1000)
        d = rv.save_draft(self.as_("qs"), self.wo, {"items": self.items(rate=350), "weekly_advance_per_person": 2000, "validity_months": 12, "reason": "Rate revised from January"})
        p = d["pending_revision"]
        self.assertEqual((d["value"], d["revision_no"], d["weekly_advance_per_person"], p["revision_no"], p["status"], p["old_value"], p["new_value"], p["value_change"]),
                         (75000.0, 0, 1500.0, 1, "draft", 75000.0, 80000.0, 5000.0))
        self.assertEqual(sorted(c["field"] for c in p["changes"]), ["expiry_date", "validity_months", "weekly_advance_per_person"])
        self.assertEqual([(i["name"], i["change"], i["old"]["rate"], i["new"]["rate"]) for i in p["item_changes"]], [("Column shuttering", "changed", 300.0, 350.0)])
        self.assertEqual([(i["name"], i["rate"]) for i in p["items"]], [("Column shuttering", 350.0), ("Carpenter", 900.0)])
        with self.assertRaises(Forbidden):
            rv.submit(self.as_("qs"), self.wo)                               # the PM submits
        d = rv.submit(self.as_("pm"), self.wo)
        self.assertEqual((d["pending_revision"]["status"], d["pending_revision"]["waiting_on_name"], d["value"], d["status"]), ("pending_approval", "Lokesh", 75000.0, "active"))
        self.assertEqual(att.my_day(self.as_("se1"), "cif", day())["work_orders"][0]["number"], "CIF/WO/001")        # work goes on under the old terms
        self.assertEqual([(w["kind"], w["number"], w["value"]) for w in inbox.waiting(self.as_("ops"))], [("Work order revision", "CIF/WO/001 R1", 80000.0)])
        self.assertEqual(wo.get_work_order(self.as_("ops"), self.wo)["pending_revision"]["actions"], ["approve", "return"])        # ops has no labour role: the reporting line is enough
        with self.assertRaises(RuleError):
            rv.save_draft(self.as_("qs"), self.wo, {"terms": "x"})            # not while it waits
        for who in ("pm", "qs", "acc", "se1"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                rv.approve(self.as_(who), self.wo)
        d = rv.approve(self.as_("ops"), self.wo, "ok")
        self.assertEqual((d["value"], d["revision_no"], d["weekly_advance_per_person"], d["validity_months"], d["pending_revision"], d["number"]), (80000.0, 1, 2000.0, 12, None, "CIF/WO/001"))
        self.assertEqual([(r["revision_no"], r["value"], r["approved_by_name"], r["current"]) for r in d["revisions"]], [(0, 75000.0, "Project Manager", False), (1, 80000.0, "Lokesh", True)])
        self.assertEqual(wo.list_work_orders(self.as_("pm"))["work_orders"][0]["value"], 80000.0)

    def test_within_the_pms_limit_it_takes_effect_at_once_and_above_it_goes_up(self):
        rv.save_draft(self.as_("pm"), self.wo, {"expected_strength": 20, "reason": "More gangs"})
        d = rv.submit(self.as_("pm"), self.wo)
        self.assertEqual((d["revision_no"], d["expected_strength"], d["pending_revision"]), (1, 20, None))
        self.limit(76000, 77000)
        rv.save_draft(self.as_("pm"), self.wo, {"items": self.items(qty=110), "reason": "Extra bay"})          # Rs 78,000: above both
        self.assertEqual(rv.submit(self.as_("pm"), self.wo)["pending_revision"]["waiting_on_name"], "Murali")

    def test_a_reason_and_a_real_change_are_needed(self):
        rv.save_draft(self.as_("pm"), self.wo, {"items": self.items(rate=320)})
        with self.assertRaises(RuleError):
            rv.submit(self.as_("pm"), self.wo)                               # no reason
        rv.save_draft(self.as_("pm"), self.wo, {"items": self.items(), "reason": "x"})
        with self.assertRaises(RuleError):
            rv.submit(self.as_("pm"), self.wo)                               # nothing changed
        self.assertEqual(rv.discard(self.as_("pm"), self.wo)["pending_revision"], None)
        with self.assertRaises(RuleError):
            rv.discard(self.as_("pm"), self.wo)

    def test_vendor_and_work_head_cannot_change_and_only_an_active_work_order_is_revised(self):
        for bad in ({"vendor_id": "other"}, {"work_head_id": "other"}):
            with self.assertRaises(RuleError):
                rv.save_draft(self.as_("pm"), self.wo, dict(bad, reason="x"))
        d = wo.create_draft(self.as_("qs"), {"site_id": "cif", "work_head_id": self.wh, "vendor_id": self.vendor})
        with self.assertRaises(RuleError):
            rv.save_draft(self.as_("pm"), d["id"], {"terms": "x", "reason": "x"})
        team.update_project(self.as_("admin"), "cif", {"status": "on_hold"})
        with self.assertRaises(RuleError):
            rv.save_draft(self.as_("pm"), self.wo, {"terms": "x", "reason": "x"})

    def test_returned_goes_back_to_draft_with_the_comment(self):
        self.limit(1000)
        rv.save_draft(self.as_("pm"), self.wo, {"items": self.items(rate=400), "reason": "Rate"})
        rv.submit(self.as_("pm"), self.wo)
        with self.assertRaises(RuleError):
            rv.send_back(self.as_("ops"), self.wo, "")
        d = rv.send_back(self.as_("ops"), self.wo, "Too high")
        self.assertEqual((d["pending_revision"]["status"], d["pending_revision"]["last_remarks"], d["value"]), ("draft", "Too high", 75000.0))
        d = rv.save_draft(self.as_("pm"), self.wo, {"items": self.items(rate=320)})
        self.assertEqual(rv.submit(self.as_("pm"), self.wo)["pending_revision"]["new_value"], 77000.0)
        self.assertEqual(rv.approve(self.as_("md"), self.wo)["revisions"][-1]["approved_by_name"], "Murali")     # the top of the line steps in

    def test_site_engineer_sees_no_revision_money_and_outsiders_nothing(self):
        self.limit(1000)
        rv.save_draft(self.as_("pm"), self.wo, {"items": self.items(rate=400), "reason": "Rate up to 400"})
        rv.submit(self.as_("pm"), self.wo)
        d = wo.get_work_order(self.as_("se1"), self.wo)
        self.assertEqual((d["pending_revision"], [r["reason"] for r in d["revisions"]]), (None, [None]))
        self.assertNotIn("400.0", str(d))                         # the new rate ("400" alone can turn up inside a random id)
        self.assertNotIn("Rate up to 400", str(d))
        for who in ("out", "se2"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                rv.approve(self.as_(who), self.wo)
            with self.assertRaises((Forbidden, NotFound), msg=who):
                rv.save_draft(self.as_(who), self.wo, {"terms": "x"})

    def test_the_new_weekly_advance_applies_from_the_next_payment_list(self):
        self.approved()
        rv.save_draft(self.as_("pm"), self.wo, {"weekly_advance_per_person": 3000, "reason": "Advance doubled"})
        rv.submit(self.as_("pm"), self.wo)
        p = pay.generate(self.as_("qs"), {"site_id": "cif", "period_to": day()})
        self.assertEqual((p["rows"][0]["rate_per_person"], p["rows"][0]["recommended_amount"]), (3000.0, 5000.0))     # 10 man-days / 6 x 3,000
