"""Work orders end to end through the use-cases: drafting, submitting, routing by limit, approving,
returning, taking over, cancelling, engineers, and what each role sees."""
import datetime as dt

from app import db
from app.core import Forbidden, NotFound
from app.domain.model import RuleError
from app.labour import access, masters, team, vendors
from app.labour import work_orders as wo

from .support import LabourCase

JUNK = [None, "", "abc", -1, 0, 1e300, -1e300, "1e400", "NaN", [], {}, [1, "x"], {"a": 1}, "9" * 400, True, "2026-13-45", "'; DROP TABLE x;--"]
TODAY = dt.date.today()
day = lambda n=0: (TODAY + dt.timedelta(days=n)).isoformat()


def keys(payload, found=None) -> set:
    found = set() if found is None else found
    if isinstance(payload, dict):
        for k, v in payload.items():
            found.add(k)
            keys(v, found)
    elif isinstance(payload, list):
        for v in payload:
            keys(v, found)
    return found


class WorkOrders(LabourCase):
    """Reporting line: qs, se1, se2 -> pm -> ops -> md. Limits: pm 2,00,000; ops 10,00,000; md no ceiling."""

    def setUp(self):
        super().setUp()
        admin = self.as_("admin")
        for member, role in (("pm", "pm"), ("qs", "qs"), ("se1", "site_engineer"), ("se2", "site_engineer")):
            team.set_team_member(admin, "cif", {"member_id": member, "role": role})
        for member, role in (("md", "managing_partner"), ("acc", "accounts")):
            team.set_global_role(admin, {"member_id": member, "role": role, "on": True})
        team.set_limit(admin, {"member_id": "pm", "wo_limit": 200000})
        team.set_limit(admin, {"member_id": "ops", "wo_limit": 1000000})
        team.set_limit(admin, {"member_id": "md", "wo_unlimited": True})
        qs = self.as_("qs")
        self.wh = masters.add_work_head(qs, "cif", {"name": "Shuttering"})["id"]
        subs = masters.add_sub_head(qs, self.wh, {"name": "Column shuttering", "unit": "sq m", "boq_quantity": 1000})
        subs = masters.add_sub_head(qs, self.wh, {"name": "Slab shuttering", "unit": "sq m", "boq_quantity": 2000})
        self.col = next(s["id"] for s in subs["sub_heads"] if s["name"] == "Column shuttering")
        self.slab = next(s["id"] for s in subs["sub_heads"] if s["name"] == "Slab shuttering")
        cats = {c["name"]: c["id"] for c in masters.labour_categories(qs)["categories"]}
        self.carp, self.helper = cats["Carpenter"], cats["Male helper"]
        self.vendor = vendors.create_vendor(qs, {"name": "Mandal", "mobile": "9848000101"})["id"]

    def body(self, **over):
        b = {"site_id": "cif", "work_head_id": self.wh, "vendor_id": self.vendor, "wo_date": day(), "start_date": day(1), "validity_months": 6,
             "expected_strength": 12, "weekly_advance_per_person": 1500, "sd_pct": 5, "terms": "As per quotation", "in_charge_id": "pm",
             "items": [{"basis": "prw", "sub_head_id": self.col, "quantity": 500, "rate": 310}]}       # Rs 1,55,000
        b.update(over)
        return b

    def active(self, **over):
        d = wo.create_draft(self.as_("qs"), self.body(**over))
        return wo.submit(self.as_("pm"), d["id"])

    # -- drafting
    def test_qs_drafts_and_the_value_is_worked_out_by_the_server(self):
        d = wo.create_draft(self.as_("qs"), self.body(items=[{"basis": "prw", "sub_head_id": self.col, "quantity": "500.5", "rate": "310.25", "amount": 1},
                                                             {"basis": "nmr", "hours_per_day": 8, "labour_category_id": self.carp, "quantity": 100, "rate": 950},
                                                             {"basis": "nmr_ot", "labour_category_id": self.carp, "quantity": 40, "rate": 150}]))
        self.assertEqual((d["status"], d["number"], d["value"]), ("draft", None, 155280.13 + 95000 + 6000))
        self.assertEqual([(i["name"], i["unit"], i["amount"]) for i in d["items"]],
                         [("Column shuttering", "sq m", 155280.13), ("Carpenter", "man-day", 95000.0), ("Carpenter", "hour", 6000.0)])
        self.assertEqual(d["actions"], ["edit", "delete"])

    def test_a_pm_approves_a_draft_raised_by_someone_else(self):
        d = wo.create_draft(self.as_("qs"), self.body())
        seen = wo.get_work_order(self.as_("pm"), d["id"])
        self.assertTrue(seen["submit_is_approval"])
        self.assertIn("submit", seen["actions"])
        self.assertFalse(d["submit_is_approval"])
        own = wo.create_draft(self.as_("pm"), self.body())
        self.assertFalse(own["submit_is_approval"])

    def test_a_draft_may_be_incomplete_but_cannot_be_submitted(self):
        d = wo.create_draft(self.as_("qs"), {"site_id": "cif", "work_head_id": self.wh, "vendor_id": self.vendor})
        self.assertEqual((d["status"], d["sd_pct"], d["items"]), ("draft", 5.0, []))
        with self.assertRaises(RuleError) as e:
            wo.submit(self.as_("pm"), d["id"])
        self.assertIn("required", str(e.exception))

    def test_who_may_not_draft(self):
        for who in ("se1", "md", "acc", "admin", "out", "ops"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                wo.create_draft(self.as_(who), self.body())

    def test_draft_checks(self):
        qs = self.as_("qs")
        other = masters.add_work_head(qs, "cif", {"name": "Brickwork"})["id"]
        for bad in (self.body(work_head_id="nope"), self.body(vendor_id="nope"), self.body(work_head_id=other),                 # sub-head of another work head
                    self.body(items=[{"basis": "prw", "sub_head_id": self.col, "quantity": -1, "rate": 5}]),
                    self.body(items=[{"basis": "day", "sub_head_id": self.col, "quantity": 1, "rate": 5}]),
                    self.body(items=[{"basis": "nmr", "hours_per_day": 8, "labour_category_id": "nope", "quantity": 1, "rate": 5}]),
                    self.body(validity_months=0), self.body(sd_pct=101), self.body(in_charge_id="qs"), self.body(wo_date="31-12-2026")):
            with self.assertRaises(RuleError):
                wo.create_draft(qs, bad)

    def test_no_work_order_on_a_closed_work_head_a_blocked_vendor_or_a_project_on_hold(self):
        masters.update_work_head(self.as_("pm"), self.wh, {"status": "closed"})
        with self.assertRaises(RuleError):
            wo.create_draft(self.as_("qs"), self.body())
        masters.update_work_head(self.as_("pm"), self.wh, {"status": "active"})
        vendors.update_vendor(self.as_("acc"), self.vendor, {"status": "blocked"})
        with self.assertRaises(RuleError):
            wo.create_draft(self.as_("qs"), self.body())
        vendors.update_vendor(self.as_("acc"), self.vendor, {"status": "incomplete"})
        team.update_project(self.as_("admin"), "cif", {"status": "on_hold"})
        with self.assertRaises(RuleError):
            wo.create_draft(self.as_("qs"), self.body())

    def test_pm_completes_the_qs_draft_and_only_the_creator_deletes_it(self):
        d = wo.create_draft(self.as_("qs"), self.body(expected_strength=None))
        d2 = wo.update_draft(self.as_("pm"), d["id"], {"expected_strength": 15})
        self.assertEqual((d2["expected_strength"], d2["value"], len(d2["items"])), (15, 155000.0, 1))
        with self.assertRaises(Forbidden):
            wo.delete_draft(self.as_("pm"), d["id"])
        self.assertEqual(wo.delete_draft(self.as_("qs"), d["id"]), {"ok": True})
        with self.assertRaises(NotFound):
            wo.get_work_order(self.as_("qs"), d["id"])

    # -- submitting and routing
    def test_qs_cannot_submit(self):
        d = wo.create_draft(self.as_("qs"), self.body())
        with self.assertRaises(Forbidden):
            wo.submit(self.as_("qs"), d["id"])

    def test_within_the_pms_limit_it_is_active_at_once_and_numbered(self):
        a = self.active()
        self.assertEqual((a["status"], a["number"], a["waiting_on"], a["decided_by_name"]), ("active", "CIF/WO/001", None, "Project Manager"))
        self.assertEqual(self.active(items=[{"basis": "prw", "sub_head_id": self.slab, "quantity": 10, "rate": 100}])["number"], "CIF/WO/002")
        note = db.row(self.conn, "SELECT text FROM notifications WHERE member_id='ops' ORDER BY id LIMIT 1")["text"]
        self.assertIn("CIF/WO/001", note)
        self.assertIn("within their limit", note)

    def test_above_the_pms_limit_it_waits_on_the_next_person_who_covers_it(self):
        d = self.active(items=[{"basis": "prw", "sub_head_id": self.col, "quantity": 1000, "rate": 310}])        # Rs 3,10,000
        self.assertEqual((d["status"], d["waiting_on"], d["number"]), ("pending_approval", "ops", "CIF/WO/001"))
        self.assertEqual(wo.waiting_count(self.as_("ops")), 1)
        big = self.active(items=[{"basis": "prw", "sub_head_id": self.slab, "quantity": 2000, "rate": 600}])    # Rs 12,00,000
        self.assertEqual(big["waiting_on"], "md")
        self.assertIn("passing over Lokesh", big["history"][-1]["remarks"])

    def test_exactly_at_the_limit_is_within_it_one_paisa_over_is_not(self):
        at = self.active(items=[{"basis": "prw", "sub_head_id": self.col, "quantity": 1, "rate": 200000}])
        over = self.active(items=[{"basis": "prw", "sub_head_id": self.slab, "quantity": 1, "rate": "200000.01"}])
        self.assertEqual((at["status"], over["status"]), ("active", "pending_approval"))

    def test_nobody_with_authority_is_refused_with_a_way_out(self):
        team.set_limit(self.as_("admin"), {"member_id": "md", "wo_limit": ""})
        d = wo.create_draft(self.as_("qs"), self.body(items=[{"basis": "prw", "sub_head_id": self.slab, "quantity": 2000, "rate": 600}]))
        with self.assertRaises(RuleError) as e:
            wo.submit(self.as_("pm"), d["id"])
        self.assertIn("administrator", str(e.exception))
        self.assertEqual(wo.get_work_order(self.as_("pm"), d["id"])["number"], None)        # no number was used up

    def test_incomplete_or_wrong_items_stop_submission(self):
        for items in ([], [{"basis": "prw", "sub_head_id": self.col, "quantity": 0, "rate": 310}], [{"basis": "prw", "sub_head_id": self.col, "quantity": 5, "rate": 0}],
                      [{"basis": "prw", "sub_head_id": self.col, "quantity": 5, "rate": 1}, {"basis": "prw", "sub_head_id": self.col, "quantity": 5, "rate": 1}],
                      [{"basis": "nmr_ot", "labour_category_id": self.carp, "quantity": 5, "rate": 100}]):
            d = wo.create_draft(self.as_("qs"), self.body(items=items))
            with self.assertRaises(RuleError, msg=items):
                wo.submit(self.as_("pm"), d["id"])

    # -- deciding
    def pending(self):
        return self.active(items=[{"basis": "prw", "sub_head_id": self.col, "quantity": 1000, "rate": 310}])

    def test_approver_up_the_line_decides_without_being_on_the_project(self):
        p = self.pending()
        seen = wo.get_work_order(self.as_("ops"), p["id"])                 # ops holds no labour role at all
        self.assertEqual((seen["actions"], seen["value"]), (["approve", "return"], 310000.0))
        self.assertEqual([w["number"] for w in wo.list_work_orders(self.as_("ops"))["work_orders"]], ["CIF/WO/001"])
        done = wo.approve(self.as_("ops"), p["id"], "Rates checked")
        self.assertEqual((done["status"], done["decided_by_name"], done["last_remarks"]), ("active", "Lokesh", "Rates checked"))
        self.assertIn("approved by Lokesh", db.row(self.conn, "SELECT text FROM notifications WHERE member_id='qs' ORDER BY id DESC LIMIT 1")["text"])
        self.assertEqual(wo.get_work_order(self.as_("ops"), p["id"])["actions"], [])   # still visible to the person who decided it

    def test_only_the_person_it_waits_on_decides(self):
        p = self.pending()
        for who in ("pm", "qs", "md", "admin", "out"):
            with self.assertRaises((RuleError, NotFound), msg=who):
                wo.approve(self.as_(who), p["id"], "ok")
        self.assertEqual(wo.get_work_order(self.as_("pm"), p["id"])["status"], "pending_approval")

    def test_nobody_approves_their_own_above_their_limit(self):
        p = self.pending()
        with self.assertRaises(RuleError):
            wo.approve(self.as_("pm"), p["id"], "mine")

    def test_return_needs_a_comment_and_goes_back_to_draft_keeping_its_number(self):
        p = self.pending()
        for empty in ("", "   ", None):
            with self.assertRaises(RuleError):
                wo.send_back(self.as_("ops"), p["id"], empty)
        back = wo.send_back(self.as_("ops"), p["id"], "Rate too high")
        self.assertEqual((back["status"], back["last_remarks"], back["number"]), ("draft", "Rate too high", "CIF/WO/001"))
        fixed = wo.update_draft(self.as_("qs"), p["id"], {"items": [{"basis": "prw", "sub_head_id": self.col, "quantity": 1000, "rate": 150}]})
        self.assertEqual(wo.submit(self.as_("pm"), fixed["id"])["status"], "active")            # Rs 1,50,000: now within the PM's limit
        self.assertEqual(wo.get_work_order(self.as_("pm"), p["id"])["number"], "CIF/WO/001")

    def test_cannot_change_vendor_or_work_head_once_numbered(self):
        p = self.pending()
        wo.send_back(self.as_("ops"), p["id"], "x")
        v2 = vendors.create_vendor(self.as_("qs"), {"name": "Raju", "mobile": "9848000102"})["id"]
        with self.assertRaises(RuleError):
            wo.update_draft(self.as_("qs"), p["id"], {"vendor_id": v2})

    def test_cannot_edit_while_pending_or_active_or_decide_twice(self):
        p = self.pending()
        with self.assertRaises(RuleError):
            wo.update_draft(self.as_("qs"), p["id"], {"terms": "changed"})
        wo.approve(self.as_("ops"), p["id"])
        for call in (lambda: wo.approve(self.as_("ops"), p["id"]), lambda: wo.send_back(self.as_("ops"), p["id"], "x"),
                     lambda: wo.update_draft(self.as_("pm"), p["id"], {"terms": "changed"}), lambda: wo.submit(self.as_("pm"), p["id"])):
            with self.assertRaises(RuleError):
                call()

    def test_limit_cut_after_sending_stops_the_approval(self):
        p = self.pending()
        team.set_limit(self.as_("admin"), {"member_id": "ops", "wo_limit": 1000})
        with self.assertRaises(RuleError) as e:
            wo.approve(self.as_("ops"), p["id"])
        self.assertIn("above your limit", str(e.exception))

    def test_take_over_by_someone_above_with_a_reason(self):
        p = self.pending()
        self.assertEqual(wo.get_work_order(self.as_("md"), p["id"])["actions"], ["take_over"])
        with self.assertRaises(RuleError):
            wo.take_over(self.as_("md"), p["id"], "")
        with self.assertRaises(RuleError):
            wo.take_over(self.as_("pm"), p["id"], "I want it")                          # below, not above
        t = wo.take_over(self.as_("md"), p["id"], "Lokesh is on leave")
        self.assertEqual((t["waiting_on"], t["actions"]), ("md", ["approve", "return"]))
        self.assertIn("took over", db.row(self.conn, "SELECT text FROM notifications WHERE member_id='ops' ORDER BY id DESC LIMIT 1")["text"])
        self.assertEqual(wo.approve(self.as_("md"), p["id"])["status"], "active")
        with self.assertRaises(RuleError):
            wo.approve(self.as_("ops"), p["id"])

    # -- cancelling
    def test_pm_cancels_with_a_reason_and_it_keeps_its_number(self):
        a = self.active()
        with self.assertRaises(RuleError):
            wo.cancel(self.as_("pm"), a["id"], "")
        with self.assertRaises(Forbidden):
            wo.cancel(self.as_("qs"), a["id"], "wrong vendor")
        c = wo.cancel(self.as_("pm"), a["id"], "Vendor backed out")
        self.assertEqual((c["status"], c["number"], c["actions"]), ("cancelled", "CIF/WO/001", []))
        with self.assertRaises(RuleError):
            wo.cancel(self.as_("pm"), a["id"], "again")
        self.assertEqual(self.active()["number"], "CIF/WO/002")

    def test_a_pending_one_can_be_withdrawn_by_cancelling(self):
        p = self.pending()
        self.assertEqual(wo.cancel(self.as_("pm"), p["id"], "Raised by mistake")["status"], "cancelled")
        self.assertEqual(wo.waiting_count(self.as_("ops")), 0)

    # -- engineers
    def test_pm_assigns_site_engineers_of_the_project(self):
        a = self.active()
        out = wo.set_engineers(self.as_("pm"), a["id"], {"member_ids": ["se1", "se2"]})
        self.assertEqual([e["name"] for e in out["engineers"]], ["Shiva", "Shankar"])
        out = wo.set_engineers(self.as_("pm"), a["id"], {"member_ids": ["se2"]})
        self.assertEqual([e["member_id"] for e in out["engineers"]], ["se2"])
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_wo_engineers WHERE wo_id=?", (a["id"],))["n"], 2)   # the removal is kept
        for bad in (["qs"], ["out"], ["nobody"], "se1"):
            with self.assertRaises(RuleError, msg=bad):
                wo.set_engineers(self.as_("pm"), a["id"], {"member_ids": bad})
        with self.assertRaises(Forbidden):
            wo.set_engineers(self.as_("qs"), a["id"], {"member_ids": ["se1"]})

    # -- what each role sees
    def test_site_engineer_sees_only_assigned_active_work_orders_and_never_money(self):
        a = self.active()
        self.assertEqual(wo.list_work_orders(self.as_("se1"))["work_orders"], [])
        with self.assertRaises(NotFound):
            wo.get_work_order(self.as_("se1"), a["id"])
        wo.set_engineers(self.as_("pm"), a["id"], {"member_ids": ["se1"]})
        lst = wo.list_work_orders(self.as_("se1"))
        det = wo.get_work_order(self.as_("se1"), a["id"])
        self.assertEqual((det["number"], det["vendor"], det["expected_strength"], det["items"][0]["quantity"], det["actions"]), ("CIF/WO/001", "Mandal", 12, 500.0, []))
        self.assertEqual((keys(lst) | keys(det)) & (access.MONEY_KEYS | access.BANK_KEYS), set())
        with self.assertRaises(NotFound):
            wo.get_work_order(self.as_("se2"), a["id"])

    def test_people_off_the_project_see_nothing(self):
        a = self.active()
        with self.assertRaises(NotFound):
            wo.get_work_order(self.as_("out"), a["id"])
        self.assertEqual(wo.list_work_orders(self.as_("out"))["work_orders"], [])
        self.assertEqual(wo.list_work_orders(self.as_("ops"))["work_orders"], [])        # in the line, but nothing waited on him

    def test_head_office_sees_all_with_money(self):
        a = self.active()
        for who in ("md", "acc", "admin"):
            self.assertEqual(wo.get_work_order(self.as_(who), a["id"])["value"], 155000.0, who)

    def test_warning_when_orders_exceed_the_boq(self):
        self.active(items=[{"basis": "prw", "sub_head_id": self.col, "quantity": 600, "rate": 100}])
        second = self.active(items=[{"basis": "prw", "sub_head_id": self.col, "quantity": 500, "rate": 100}])
        self.assertEqual(second["status"], "active")                                    # it warns, it does not block
        self.assertIn("1100 sq m ordered across work orders, against a BOQ quantity of 1000", second["warnings"][0])
        self.assertIn("tax and Tally details are not complete", second["warnings"][-1])

    def test_expired_is_shown_not_stored(self):
        with self.assertRaises(RuleError):
            self.active(start_date=day(-400), validity_months=6)               # cannot be issued already expired
        a = self.active(start_date=day(-170), validity_months=6)
        self.conn.execute("UPDATE lb_wo_revisions SET expiry_date=? WHERE wo_id=?", (day(-1), a["id"]))
        a = wo.get_work_order(self.as_("pm"), a["id"])
        self.assertEqual((a["status"], a["shown_status"], a["status_name"]), ("active", "expired", "Expired"))

    def test_every_step_is_in_the_history(self):
        p = self.pending()
        wo.send_back(self.as_("ops"), p["id"], "Rate too high")
        wo.submit(self.as_("pm"), p["id"])
        wo.approve(self.as_("ops"), p["id"], "ok now")
        acts = [h["action"] for h in wo.get_work_order(self.as_("pm"), p["id"])["history"]]
        self.assertEqual(acts, ["Draft created", "Submitted for approval to Lokesh", "Returned", "Submitted for approval to Lokesh", "Approved"])

    def test_form_options(self):
        o = wo.form_options(self.as_("qs"), "cif")
        self.assertEqual(([h["name"] for h in o["work_heads"]], [v["name"] for v in o["vendors"]], [p["id"] for p in o["pms"]], len(o["categories"])), (["Shuttering"], ["Mandal"], ["pm"], 9))
        with self.assertRaises(Forbidden):
            wo.form_options(self.as_("se1"), "cif")

    def test_junk_input_is_refused_never_crashes(self):
        qs, pm = self.as_("qs"), self.as_("pm")
        d = wo.create_draft(qs, self.body())
        a = self.active()
        fields = ["site_id", "work_head_id", "vendor_id", "wo_date", "start_date", "validity_months", "expected_strength", "weekly_advance_per_person", "sd_pct", "terms", "in_charge_id", "items"]
        calls = [
            lambda j: wo.create_draft(qs, {k: j for k in fields}),
            lambda j: wo.create_draft(qs, self.body(items=j)),
            lambda j: wo.create_draft(qs, self.body(items=[{"basis": j, "sub_head_id": j, "labour_category_id": j, "quantity": j, "rate": j}])),
            lambda j: wo.update_draft(qs, d["id"], {k: j for k in fields if k != "site_id"}),
            lambda j: wo.update_draft(qs, j, {"terms": "x"}),
            lambda j: wo.submit(pm, j), lambda j: wo.approve(pm, j, j), lambda j: wo.send_back(pm, a["id"], j),
            lambda j: wo.take_over(pm, a["id"], j), lambda j: wo.cancel(pm, d["id"], j),
            lambda j: wo.set_engineers(pm, a["id"], {"member_ids": j}), lambda j: wo.get_work_order(pm, j), lambda j: wo.delete_draft(qs, j),
        ]
        for n, call in enumerate(calls):
            for j in JUNK:
                try:
                    call(j)
                except RuleError:
                    pass
                except Exception as e:
                    self.fail("call %d with %r raised %r" % (n, j, e))


if __name__ == "__main__":
    import unittest
    unittest.main()
