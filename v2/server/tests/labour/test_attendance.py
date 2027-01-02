"""Daily labour entry through the use-cases: who enters what, what is refused, provisional vendors,
no-work days, the status board and what a Site Engineer is sent."""
import datetime as dt

from app import db
from app.core import Forbidden, NotFound
from app.domain.model import RuleError
from app.labour import access, attendance as att, masters, team, vendors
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


class Entry(LabourCase):
    """Project CIF. qs, se1, se2 report to pm; pm to ops; ops to md. One active work order for vendor Mandal
    with a Carpenter manpower item and overtime item; se1 is assigned to it."""

    def setUp(self):
        super().setUp()
        admin = self.as_("admin")
        for member, role in (("pm", "pm"), ("qs", "qs"), ("se1", "site_engineer"), ("se2", "site_engineer")):
            team.set_team_member(admin, "cif", {"member_id": member, "role": role})
        team.set_global_role(admin, {"member_id": "md", "role": "managing_partner", "on": True})
        team.set_limit(admin, {"member_id": "pm", "wo_limit": 10000000})
        qs = self.as_("qs")
        self.wh = masters.add_work_head(qs, "cif", {"name": "Shuttering"})["id"]
        self.sub = masters.add_sub_head(qs, self.wh, {"name": "Column shuttering", "unit": "sq m", "boq_quantity": 1000})["sub_heads"][0]["id"]
        cats = {c["name"]: c["id"] for c in masters.labour_categories(qs)["categories"]}
        self.carp, self.helper, self.mason = cats["Carpenter"], cats["Male helper"], cats["Mason"]
        self.vendor = vendors.create_vendor(qs, {"name": "Mandal", "mobile": "9848000101"})["id"]
        self.wo = self.order(self.vendor, nmr=True)
        wo.set_engineers(self.as_("pm"), self.wo, {"member_ids": ["se1"]})

    def order(self, vendor, nmr=False, sub=None):
        items = [{"basis": "prw", "sub_head_id": sub or self.sub, "quantity": 100, "rate": 300}]
        if nmr:
            items += [{"basis": "nmr", "hours_per_day": 8, "labour_category_id": self.carp, "quantity": 50, "rate": 900}, {"basis": "nmr_ot", "labour_category_id": self.carp, "quantity": 20, "rate": 150}]
        d = wo.create_draft(self.as_("qs"), {"site_id": "cif", "work_head_id": self.wh, "vendor_id": vendor, "wo_date": day(-5), "start_date": day(-5), "validity_months": 6,
                                             "expected_strength": 12, "weekly_advance_per_person": 1500, "sd_pct": 5, "in_charge_id": "pm", "items": items})
        return wo.submit(self.as_("pm"), d["id"])["id"]

    def entry(self, who="se1", **over):
        b = {"site_id": "cif", "day": day(), "wo_id": self.wo, "lines": [{"labour_category_id": self.carp, "prw_full": 8, "prw_half": 2}, {"labour_category_id": self.helper, "prw_full": 4}]}
        b.update(over)
        return att.save_entry(self.as_(who), b)

    # -- entering
    def test_engineer_enters_his_count_and_man_days_are_worked_out(self):
        e = self.entry()
        self.assertEqual((e["man_days_prw"], e["man_days_nmr"], e["man_days"], e["headcount"]), (13.0, 0.0, 13.0, 14))
        self.assertEqual((e["engineer_name"], e["entered_by_name"], e["on_behalf_of_name"], e["confirmer_name"], e["confirmed"]), ("Shiva", "Shiva", None, "Project Manager", False))
        self.assertEqual([l["name"] for l in e["lines"]], ["Carpenter", "Male helper"])

    def test_saving_again_replaces_the_count_it_does_not_add(self):
        self.entry()
        e = self.entry(lines=[{"labour_category_id": self.carp, "prw_full": 5}])
        self.assertEqual((e["man_days"], len(e["lines"])), (5.0, 1))
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_attendance_entries")["n"], 1)

    def test_rows_left_at_zero_are_ignored_and_nothing_at_all_is_refused(self):
        e = self.entry(lines=[{"labour_category_id": self.carp, "prw_full": 3}, {"labour_category_id": self.mason, "prw_full": 0, "prw_half": ""}])
        self.assertEqual(len(e["lines"]), 1)
        with self.assertRaises(RuleError) as x:
            self.entry(lines=[{"labour_category_id": self.carp, "prw_full": 0}])
        self.assertIn("No labour today", str(x.exception))

    def test_no_labour_today_is_an_explicit_zero(self):
        with self.assertRaises(RuleError):
            self.entry(no_labour=True, lines=[{"labour_category_id": self.carp, "prw_full": 9}])       # one or the other
        e = self.entry(no_labour=True, lines=[])
        self.assertEqual((e["no_labour"], e["lines"], e["man_days"]), (True, [], 0.0))

    def test_daily_wage_workers_only_for_categories_on_the_work_order_and_a_purpose_is_needed(self):
        with self.assertRaises(RuleError):
            self.entry(lines=[{"labour_category_id": self.helper, "nmr_full": 2}], nmr_purpose="shifting")       # no manpower item for helpers
        with self.assertRaises(RuleError):
            self.entry(lines=[{"labour_category_id": self.helper, "nmr_ot_hours": 2}], nmr_purpose="shifting")
        with self.assertRaises(RuleError):
            self.entry(lines=[{"labour_category_id": self.carp, "nmr_full": 2}])                                  # no purpose
        e = self.entry(lines=[{"labour_category_id": self.carp, "prw_full": 6, "nmr_full": 3, "nmr_half": 1, "nmr_ot_hours": "4.5"}], nmr_purpose="Shifting material")
        self.assertEqual((e["man_days_prw"], e["man_days_nmr"], e["ot_hours"], e["nmr_purpose"]), (6.0, 3.5, 4.5, "Shifting material"))

    def test_bad_counts_are_refused(self):
        for line in ({"labour_category_id": self.carp, "prw_full": -1}, {"labour_category_id": self.carp, "prw_full": 2.5}, {"labour_category_id": self.carp, "prw_full": "abc"},
                     {"labour_category_id": "nope", "prw_full": 1}, {"labour_category_id": self.carp, "prw_full": 99999}):
            with self.assertRaises(RuleError, msg=line):
                self.entry(lines=[line])
        with self.assertRaises(RuleError):
            self.entry(lines=[{"labour_category_id": self.carp, "prw_full": 1}, {"labour_category_id": self.carp, "prw_full": 2}])

    # -- who may enter
    def test_only_the_assigned_engineer_enters_for_a_work_order(self):
        with self.assertRaises(Forbidden):
            self.entry("se2")
        with self.assertRaises(Forbidden):
            self.entry("se1", engineer_id="se2")                       # an engineer cannot enter as someone else
        for who in ("md", "admin", "out", "acc"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                self.entry(who)

    def test_pm_or_qs_fills_on_behalf_and_both_names_are_kept(self):
        e = self.entry("qs", engineer_id="se1")
        self.assertEqual((e["engineer_name"], e["entered_by_name"], e["on_behalf_of_name"]), ("Shiva", "QS", "Shiva"))
        with self.assertRaises(RuleError):
            self.entry("qs", engineer_id="se2")                        # not assigned to this work order
        with self.assertRaises(RuleError):
            self.entry("pm")                                            # never under his own name: the engineer could enter the same labour again
        self.assertEqual(att.my_day(self.as_("pm"), "cif", day())["work_orders"], [])

    def test_only_against_an_active_work_order(self):
        wo.cancel(self.as_("pm"), self.wo, "wrong vendor")
        with self.assertRaises(RuleError):
            self.entry()

    def test_two_engineers_on_one_vendor_each_enter_their_own_and_must_say_where(self):
        wo.set_engineers(self.as_("pm"), self.wo, {"member_ids": ["se1", "se2"]})
        with self.assertRaises(RuleError) as x:
            self.entry("se1")
        self.assertIn("Work location", str(x.exception))
        a = self.entry("se1", activity_note="Pour 1", lines=[{"labour_category_id": self.carp, "nmr_full": 5}], nmr_purpose="Pour 1 shuttering")
        b = self.entry("se2", activity_note="Pour 2", lines=[{"labour_category_id": self.carp, "nmr_full": 15}], nmr_purpose="Pour 2 shuttering")
        self.assertEqual((a["man_days_nmr"], b["man_days_nmr"]), (5.0, 15.0))
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_attendance_entries")["n"], 2)
        self.entry("se2", no_labour=True, lines=[])                               # a "no labour" mark needs no location

    def test_location_is_optional_with_one_engineer(self):
        self.assertIsNone(self.entry()["activity_note"])

    # -- dates
    def test_dates(self):
        self.entry(day=day(-2))
        for bad in (day(1), day(-3), "", "20-12-2026", None):
            with self.assertRaises(RuleError, msg=bad):
                self.entry(day=bad)

    def test_back_date_window_follows_the_setting(self):
        masters.update_settings(self.as_("admin"), {"backdate_days": 0})
        with self.assertRaises(RuleError):
            self.entry(day=day(-1))
        self.entry(day=day())

    def test_closed_project_takes_no_entries(self):
        team.update_project(self.as_("admin"), "cif", {"status": "closed"})
        with self.assertRaises(RuleError):
            self.entry()

    # -- no-work day
    def test_no_work_day_needs_a_reason_and_blocks_entry_until_removed(self):
        with self.assertRaises(Forbidden):
            att.set_no_work(self.as_("se1"), "cif", day(), {"reason": "rain"})
        with self.assertRaises(RuleError):
            att.set_no_work(self.as_("pm"), "cif", day(), {"reason": "strike"})
        with self.assertRaises(RuleError):
            att.set_no_work(self.as_("pm"), "cif", day(), {"reason": "other"})             # "other" needs a note
        s = att.set_no_work(self.as_("qs"), "cif", day(), {"reason": "rain"})
        self.assertEqual((s["shown_status"], s["no_work_reason_name"]), ("no_work", "Rain"))
        with self.assertRaises(RuleError):
            self.entry()
        self.assertEqual(att.set_no_work(self.as_("pm"), "cif", day(), {"reason": ""})["shown_status"], "not_entered")
        self.entry()
        with self.assertRaises(RuleError):
            att.set_no_work(self.as_("pm"), "cif", day(), {"reason": "holiday"})           # labour already entered

    # -- provisional
    def test_vendor_without_a_work_order_is_recorded_provisionally_from_the_list(self):
        v2 = vendors.create_vendor(self.as_("qs"), {"name": "Raju", "mobile": "9848000102"})["id"]
        e = att.save_provisional(self.as_("se1"), {"site_id": "cif", "day": day(), "vendor_id": v2, "work_head_id": self.wh, "lines": [{"labour_category_id": self.mason, "prw_full": 6}]})
        self.assertEqual((e["provisional"], e["wo_id"], e["man_days"]), (True, None, 6.0))
        for bad in ({"vendor_id": "new vendor name"}, {"vendor_id": self.vendor},                                      # unknown; already has a work order here
                    {"work_head_id": "nope"}, {"lines": []}, {"lines": [{"labour_category_id": self.carp, "nmr_full": 1}]}):
            body = {"site_id": "cif", "day": day(), "vendor_id": v2, "work_head_id": self.wh, "lines": [{"labour_category_id": self.mason, "prw_full": 6}]}
            body.update(bad)
            with self.assertRaises(RuleError, msg=bad):
                att.save_provisional(self.as_("se1"), body)
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_vendors")["n"], 2)                               # nothing was created

    def test_pm_attaches_provisional_entries_once_the_work_order_is_active(self):
        v2 = vendors.create_vendor(self.as_("qs"), {"name": "Raju", "mobile": "9848000102"})["id"]
        sub2 = masters.add_sub_head(self.as_("qs"), self.wh, {"name": "Slab shuttering", "unit": "sq m", "boq_quantity": 500})["sub_heads"][-1]["id"]
        for n in (-1, 0):
            att.save_provisional(self.as_("se1"), {"site_id": "cif", "day": day(n), "vendor_id": v2, "work_head_id": self.wh, "lines": [{"labour_category_id": self.mason, "prw_full": 6}]})
        new = self.order(v2, sub=sub2)
        d = wo.get_work_order(self.as_("pm"), new)
        self.assertEqual((d["provisional_entries"], "attach_provisional" in d["actions"]), (2, True))
        with self.assertRaises(Forbidden):
            att.attach_provisional(self.as_("qs"), new)
        self.assertEqual(att.attach_provisional(self.as_("pm"), new), {"attached": 2})
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_attendance_entries WHERE wo_id=? AND provisional=0", (new,))["n"], 2)
        self.assertEqual(wo.get_work_order(self.as_("pm"), new)["provisional_entries"], 0)

    def test_a_provisional_entry_made_by_mistake_can_be_removed_an_ordinary_one_cannot(self):
        v2 = vendors.create_vendor(self.as_("qs"), {"name": "Raju", "mobile": "9848000102"})["id"]
        p = att.save_provisional(self.as_("se1"), {"site_id": "cif", "day": day(), "vendor_id": v2, "work_head_id": self.wh, "lines": [{"labour_category_id": self.mason, "prw_full": 6}]})
        with self.assertRaises(Forbidden):
            att.delete_provisional(self.as_("se2"), p["id"])
        self.assertEqual(att.delete_provisional(self.as_("se1"), p["id"]), {"ok": True})
        with self.assertRaises(RuleError):
            att.delete_provisional(self.as_("se1"), self.entry()["id"])

    def test_work_order_with_labour_recorded_cannot_be_cancelled(self):
        self.entry()
        with self.assertRaises(RuleError) as x:
            wo.cancel(self.as_("pm"), self.wo, "changed our mind")
        self.assertIn("an advance or a bill has been recorded", str(x.exception))

    # -- the entry screen
    def test_engineer_sees_only_his_vendors_with_yesterday_to_copy_and_no_money(self):
        other = self.order(vendors.create_vendor(self.as_("qs"), {"name": "Raju", "mobile": "9848000102"})["id"],
                           sub=masters.add_sub_head(self.as_("qs"), self.wh, {"name": "Slab", "unit": "sq m", "boq_quantity": 5})["sub_heads"][-1]["id"])
        self.entry(day=day(-1))
        m = att.my_day(self.as_("se1"), "cif", day())
        self.assertEqual([w["vendor"] for w in m["work_orders"]], ["Mandal"])
        w = m["work_orders"][0]
        self.assertEqual((w["entry"], w["previous"]["day"], [l["prw_full"] for l in w["previous"]["lines"]], w["nmr_categories"], w["ot_categories"], w["needs_activity_note"]),
                         (None, day(-1), [8, 4], [self.carp], [self.carp], False))
        self.assertEqual((m["shown_status"], m["engineer"]["name"], m["on_behalf"], len(m["categories"])), ("not_entered", "Shiva", False, 9))
        self.assertEqual(keys(m) & (access.MONEY_KEYS | access.BANK_KEYS), set())
        self.assertEqual(att.my_day(self.as_("se2"), "cif", day())["work_orders"], [])
        self.assertTrue(other)

    def test_pm_opens_an_engineers_screen_to_fill_on_his_behalf(self):
        m = att.my_day(self.as_("pm"), "cif", day(), "se1")
        self.assertEqual((m["engineer"]["name"], m["on_behalf"], [w["vendor"] for w in m["work_orders"]]), ("Shiva", True, ["Mandal"]))
        with self.assertRaises(Forbidden):
            att.my_day(self.as_("se2"), "cif", day(), "se1")
        with self.assertRaises((Forbidden, NotFound)):
            att.my_day(self.as_("out"), "cif", day())

    # -- the board
    def test_board_shows_who_has_filled_what(self):
        unassigned = self.order(vendors.create_vendor(self.as_("qs"), {"name": "Raju", "mobile": "9848000102"})["id"],
                                sub=masters.add_sub_head(self.as_("qs"), self.wh, {"name": "Slab", "unit": "sq m", "boq_quantity": 5})["sub_heads"][-1]["id"])
        b = att.board(self.as_("pm"), "cif", day())
        rows = {r["name"]: r for r in b["engineers"]}
        self.assertEqual((rows["Shiva"]["assigned"], rows["Shiva"]["filled"], rows["Shiva"]["done"], [p["vendor"] for p in rows["Shiva"]["pending"]], rows["Shiva"]["confirmer_name"]),
                         (1, 0, False, ["Mandal"], "Project Manager"))
        self.assertEqual((rows["Shankar"]["assigned"], rows["Shankar"]["done"]), (0, False))
        self.assertEqual(([u["vendor"] for u in b["unassigned"]], b["shown_status"], b["can_act"]), (["Raju"], "not_entered", True))
        self.entry()
        b = att.board(self.as_("md"), "cif", day())
        self.assertEqual((b["engineers"][1]["name"], b["engineers"][1]["done"], b["shown_status"], b["can_act"]), ("Shiva", True, "awaiting", False))
        with self.assertRaises(Forbidden):
            att.board(self.as_("se1"), "cif", day())
        self.assertTrue(unassigned)

    def test_remind_and_mark_absent(self):
        r = att.remind(self.as_("pm"), "cif", day(), {"member_id": "se1"})
        self.assertEqual(r, {"reminded": "Shiva", "pending": 1})
        self.assertIn("Mandal", db.row(self.conn, "SELECT text FROM notifications WHERE member_id='se1' ORDER BY id DESC LIMIT 1")["text"])
        with self.assertRaises(RuleError):
            att.remind(self.as_("pm"), "cif", day(), {"member_id": "se2"})              # nothing pending
        b = att.mark_absent(self.as_("pm"), "cif", day(), {"member_id": "se1"})
        self.assertTrue(next(r for r in b["engineers"] if r["name"] == "Shiva")["absent"])
        self.assertIn("Shiva is absent", db.row(self.conn, "SELECT text FROM notifications WHERE member_id='qs' ORDER BY id DESC LIMIT 1")["text"])
        self.entry("qs", engineer_id="se1")                                              # the QS fills for him
        b = att.mark_absent(self.as_("pm"), "cif", day(), {"member_id": "se1", "absent": False})
        self.assertFalse(next(r for r in b["engineers"] if r["name"] == "Shiva")["absent"])
        for who in ("se1", "md"):
            with self.assertRaises(Forbidden, msg=who):
                att.mark_absent(self.as_(who), "cif", day(), {"member_id": "se2"})

    def test_every_change_to_an_entry_is_logged_with_old_and_new(self):
        self.entry()
        self.entry(lines=[{"labour_category_id": self.carp, "prw_full": 5}])
        self.entry(lines=[{"labour_category_id": self.carp, "prw_full": 5}])            # the same again: nothing to log
        types = [e["type"] for e in db.rows(self.conn, "SELECT type FROM events WHERE type LIKE 'labour.entry.%' ORDER BY id")]
        self.assertEqual(types, ["labour.entry.saved", "labour.entry.changed"])

    def test_junk_input_is_refused_never_crashes(self):
        se, pm = self.as_("se1"), self.as_("pm")
        fields = ["site_id", "day", "wo_id", "engineer_id", "no_labour", "activity_note", "nmr_purpose", "lines"]
        calls = [
            lambda j: att.save_entry(se, {k: j for k in fields}),
            lambda j: att.save_entry(se, {"site_id": "cif", "day": day(), "wo_id": self.wo, "lines": j}),
            lambda j: att.save_entry(se, {"site_id": "cif", "day": day(), "wo_id": self.wo, "activity_note": j, "nmr_purpose": j, "no_labour": j,
                                          "lines": [{"labour_category_id": j, "prw_full": j, "prw_half": j, "nmr_full": j, "nmr_half": j, "nmr_ot_hours": j}]}),
            lambda j: att.save_entry(se, {"site_id": "cif", "day": day(), "wo_id": self.wo, "lines": [{"labour_category_id": self.carp, "prw_full": j, "nmr_ot_hours": j}]}),
            lambda j: att.save_provisional(se, {"site_id": "cif", "day": j, "vendor_id": j, "work_head_id": j, "engineer_id": j, "lines": j}),
            lambda j: att.my_day(se, j, j, j), lambda j: att.my_day(pm, "cif", day(), j), lambda j: att.board(pm, j, j), lambda j: att.board(pm, "cif", j),
            lambda j: att.set_no_work(pm, "cif", day(-1), {"reason": j, "note": j}), lambda j: att.set_no_work(pm, j, j, {"reason": "rain"}),
            lambda j: att.remind(pm, "cif", day(), {"member_id": j}), lambda j: att.mark_absent(pm, "cif", day(), {"member_id": j, "absent": j}),
            lambda j: att.delete_provisional(se, j), lambda j: att.attach_provisional(pm, j),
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
