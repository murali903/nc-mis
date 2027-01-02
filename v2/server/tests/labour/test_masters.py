"""Work head names, work heads, sub-heads (typed and uploaded), labour categories and settings."""
import io

from app import db
from app.core import Forbidden, NotFound
from app.domain.model import RuleError
from app.labour import masters, team

from .support import LabourCase

JUNK = [None, "", "abc", -1, 0, 1e300, -1e300, "1e400", "NaN", [], {}, [1, "x"], {"a": 1}, "9" * 400, True, "2026-13-45", "'; DROP TABLE x;--"]


def xlsx(rows) -> bytes:
    import openpyxl
    book = openpyxl.Workbook()
    for r in rows:
        book.active.append(r)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


class Masters(LabourCase):
    def setUp(self):
        super().setUp()
        admin = self.as_("admin")
        for member, role in (("pm", "pm"), ("qs", "qs"), ("se1", "site_engineer")):
            team.set_team_member(admin, "cif", {"member_id": member, "role": role})
        team.set_global_role(admin, {"member_id": "md", "role": "managing_partner", "on": True})
        team.set_global_role(admin, {"member_id": "acc", "role": "accounts", "on": True})
        self.wh = masters.add_work_head(self.as_("qs"), "cif", {"name": "Shuttering"})

    # -- work heads
    def test_pm_and_qs_add_work_heads_and_the_name_joins_the_company_list(self):
        masters.add_work_head(self.as_("pm"), "cif", {"name": "Brickwork", "description": "Blocks A and B"})
        self.assertEqual([w["name"] for w in masters.work_heads(self.as_("pm"), "cif")["work_heads"]], ["Brickwork", "Shuttering"])
        names = [n["name"] for n in masters.work_head_names(self.as_("md"))]
        self.assertEqual((len(names), "Brickwork" in names, names.count("Shuttering")), (13, True, 1))      # the twelve standard trades and the new one

    def test_same_name_in_different_capitals_is_one_name_and_one_work_head_per_project(self):
        with self.assertRaises(RuleError):
            masters.add_work_head(self.as_("pm"), "cif", {"name": "  shuttering "})
        self.assertEqual(len(masters.work_head_names(self.as_("md"))), 12)

    def test_same_trade_on_another_project_reuses_the_name(self):
        team.set_team_member(self.as_("admin"), "zpb", {"member_id": "pm", "role": "pm"})
        masters.add_work_head(self.as_("pm"), "zpb", {"name": "SHUTTERING"})
        self.assertEqual(len(masters.work_head_names(self.as_("md"))), 12)

    def test_who_may_not_change_work_heads(self):
        for who in ("se1", "md", "acc", "admin", "out"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                masters.add_work_head(self.as_(who), "cif", {"name": "Painting"})
            with self.assertRaises((Forbidden, NotFound), msg=who):
                masters.add_sub_head(self.as_(who), self.wh["id"], {"name": "x", "unit": "kg", "boq_quantity": 1})

    def test_pm_of_one_project_cannot_touch_another(self):
        with self.assertRaises(NotFound):
            masters.add_work_head(self.as_("pm"), "zpb", {"name": "Painting"})
        with self.assertRaises(NotFound):
            masters.work_heads(self.as_("qs"), "zpb")

    def test_site_engineer_cannot_see_masters(self):
        with self.assertRaises(Forbidden):
            masters.work_heads(self.as_("se1"), "cif")
        with self.assertRaises(Forbidden):
            masters.work_head(self.as_("se1"), self.wh["id"])

    def test_work_head_can_be_closed_and_reopened(self):
        self.assertEqual(masters.update_work_head(self.as_("pm"), self.wh["id"], {"status": "closed"})["status"], "closed")
        self.assertEqual(masters.update_work_head(self.as_("pm"), self.wh["id"], {"status": "active"})["status"], "active")
        with self.assertRaises(RuleError):
            masters.update_work_head(self.as_("pm"), self.wh["id"], {"status": "gone"})

    def test_closed_project_is_read_only(self):
        team.update_project(self.as_("admin"), "cif", {"status": "closed"})
        with self.assertRaises(RuleError):
            masters.add_work_head(self.as_("pm"), "cif", {"name": "Painting"})
        with self.assertRaises(RuleError):
            masters.add_sub_head(self.as_("qs"), self.wh["id"], {"name": "x", "unit": "kg", "boq_quantity": 1})
        self.assertFalse(masters.work_head(self.as_("pm"), self.wh["id"])["can_edit"])

    # -- sub-heads
    def test_sub_head_is_saved_with_three_decimals(self):
        out = masters.add_sub_head(self.as_("qs"), self.wh["id"], {"name": "Column shuttering", "unit": "sq m", "boq_quantity": "1250.4567", "specification": "12 mm ply"})
        s = out["sub_heads"][0]
        self.assertEqual((s["name"], s["unit"], s["boq_quantity"], s["specification"]), ("Column shuttering", "sq m", 1250.457, "12 mm ply"))

    def test_sub_head_checks(self):
        qs = self.as_("qs")
        masters.add_sub_head(qs, self.wh["id"], {"name": "Slab", "unit": "sq m", "boq_quantity": 10})
        for bad in ({"name": "", "unit": "sq m", "boq_quantity": 1}, {"name": "x", "unit": "litre", "boq_quantity": 1},
                    {"name": "x", "unit": "sq m", "boq_quantity": -1}, {"name": "x", "unit": "sq m", "boq_quantity": "abc"},
                    {"name": "x", "unit": "sq m", "boq_quantity": "1e400"}, {"name": "SLAB", "unit": "sq m", "boq_quantity": 1}):
            with self.assertRaises(RuleError, msg=bad):
                masters.add_sub_head(qs, self.wh["id"], bad)

    def test_sub_head_can_be_edited_and_made_inactive_never_deleted(self):
        qs = self.as_("qs")
        sid = masters.add_sub_head(qs, self.wh["id"], {"name": "Slab", "unit": "sq m", "boq_quantity": 10})["sub_heads"][0]["id"]
        out = masters.update_sub_head(qs, sid, {"boq_quantity": 12.5, "active": False})["sub_heads"][0]
        self.assertEqual((out["boq_quantity"], out["active"], out["name"]), (12.5, False, "Slab"))
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_sub_heads")["n"], 1)

    # -- upload
    def test_upload_from_excel(self):
        blob = xlsx([["Name", "Unit", "BOQ Quantity (as per BOQ)", "Specification"], ["Column shuttering", "Sq M", 1200, "12 mm ply"],
                     [None, None, None, None], ["3.3 m slab shuttering", "sq m", 850.5, None], [600, "number", 4, None]])
        out = masters.upload_sub_heads(self.as_("qs"), self.wh["id"], "boq.xlsx", blob)
        self.assertEqual(out["added"], 3)
        self.assertEqual(sorted(s["name"] for s in out["sub_heads"]), ["3.3 m slab shuttering", "600", "Column shuttering"])

    def test_upload_from_csv(self):
        blob = b"\xef\xbb\xbfname,unit,boq quantity\nBeam sides,sq m,300\nBeam bottoms,sq m,120.25\n"
        self.assertEqual(masters.upload_sub_heads(self.as_("pm"), self.wh["id"], "boq.csv", blob)["added"], 2)

    def test_upload_is_all_or_nothing_and_lists_every_problem(self):
        masters.add_sub_head(self.as_("qs"), self.wh["id"], {"name": "Slab", "unit": "sq m", "boq_quantity": 10})
        blob = xlsx([["name", "unit", "boq quantity"], ["Good one", "sq m", 5], ["Slab", "sq m", 5], ["Bad unit", "litre", 5], ["Good one", "kg", 1], ["No qty", "kg", "abc"]])
        with self.assertRaises(RuleError) as e:
            masters.upload_sub_heads(self.as_("qs"), self.wh["id"], "boq.xlsx", blob)
        msg = str(e.exception)
        for part in ("Nothing was added", "Row 3", "Row 4", "Row 5", "Row 6"):
            self.assertIn(part, msg)
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_sub_heads")["n"], 1)

    def test_upload_refuses_bad_files(self):
        qs = self.as_("qs")
        for name, blob in (("boq.xls", b"x"), ("boq.pdf", b"%PDF"), ("boq.xlsx", b"not a workbook"), ("boq.csv", b""), ("boq.csv", b"a,b\n1,2\n"),
                           ("boq.csv", b"name,unit,boq quantity\n"), ("boq.csv", b"x" * (5 * 1024 * 1024))):
            with self.assertRaises(RuleError, msg=name):
                masters.upload_sub_heads(qs, self.wh["id"], name, blob)

    # -- labour categories
    def test_everyone_in_the_module_sees_categories_only_admin_changes_them(self):
        self.assertEqual(len(masters.labour_categories(self.as_("se1"))["categories"]), 9)
        with self.assertRaises(Forbidden):
            masters.labour_categories(self.as_("out"))
        for who in ("pm", "qs", "md", "acc", "se1"):
            with self.assertRaises(Forbidden, msg=who):
                masters.save_labour_category(self.as_(who), {"name": "Welder", "skill_level": "skilled"})

    def test_admin_adds_renames_and_retires_a_category(self):
        admin = self.as_("admin")
        cats = masters.save_labour_category(admin, {"name": "Welder", "skill_level": "skilled"})["categories"]
        welder = next(c for c in cats if c["name"] == "Welder")
        with self.assertRaises(RuleError):
            masters.save_labour_category(admin, {"name": "welder", "skill_level": "skilled"})
        with self.assertRaises(RuleError):
            masters.save_labour_category(admin, {"name": "Rigger", "skill_level": "expert"})
        cats = masters.save_labour_category(admin, {"name": "Arc welder", "active": False}, welder["id"])["categories"]
        self.assertEqual([(c["name"], c["active"]) for c in cats if c["id"] == welder["id"]], [("Arc welder", False)])
        self.assertEqual(len(cats), 10)

    # -- settings
    def test_settings_start_at_the_defaults(self):
        s = {x["key"]: x["value"] for x in masters.settings(self.as_("pm"))["settings"]}
        self.assertEqual(s, {"week_start": "friday", "working_days_per_week": "6", "dlr_entry_due": "10:00", "dlr_approval_due": "10:00",
                             "backdate_days": "2", "default_sd_pct": "5", "billing_tolerance_pct": "0", "wo_expiry_warning_days": "30"})

    def test_admin_changes_settings_and_bad_values_change_nothing(self):
        admin = self.as_("admin")
        masters.update_settings(admin, {"backdate_days": 3, "default_sd_pct": "7.5", "week_start": "Monday", "dlr_entry_due": "09:30"})
        s = {x["key"]: x["value"] for x in masters.settings(admin)["settings"]}
        self.assertEqual((s["backdate_days"], s["default_sd_pct"], s["week_start"], s["dlr_entry_due"]), ("3", "7.50", "monday", "09:30"))
        for bad in ({"backdate_days": -1}, {"working_days_per_week": 8}, {"default_sd_pct": 101}, {"week_start": "funday"}, {"dlr_entry_due": "25:00"},
                    {"nonsense": 1}, {"backdate_days": 1, "default_sd_pct": "abc"}):
            with self.assertRaises(RuleError, msg=bad):
                masters.update_settings(admin, bad)
        self.assertEqual(masters.setting(admin, "c1", "backdate_days"), "3")
        with self.assertRaises(Forbidden):
            masters.update_settings(self.as_("pm"), {"backdate_days": 5})

    def test_settings_live_in_the_shared_table_under_the_modules_prefix(self):
        masters.update_settings(self.as_("admin"), {"backdate_days": 4})
        self.assertEqual([r["key"] for r in db.rows(self.conn, "SELECT key FROM settings")], ["labour.backdate_days"])

    # -- junk
    def test_junk_input_is_refused_never_crashes(self):
        qs, admin = self.as_("qs"), self.as_("admin")
        sid = masters.add_sub_head(qs, self.wh["id"], {"name": "Slab", "unit": "sq m", "boq_quantity": 10})["sub_heads"][0]["id"]
        calls = [
            lambda j: masters.add_work_head(qs, "cif", {"name": j, "name_id": j, "description": j}),
            lambda j: masters.add_work_head_name(qs, {"name": j}),
            lambda j: masters.update_work_head(qs, self.wh["id"], {"status": j, "description": j}),
            lambda j: masters.add_sub_head(qs, self.wh["id"], {"name": j, "unit": j, "boq_quantity": j, "specification": j}),
            lambda j: masters.update_sub_head(qs, sid, {"name": j, "unit": j, "boq_quantity": j, "specification": j, "active": j}),
            lambda j: masters.update_sub_head(qs, j, {"name": "x"}),
            lambda j: masters.work_head(qs, j),
            lambda j: masters.save_labour_category(admin, {"name": j, "skill_level": j, "active": j}),
            lambda j: masters.save_labour_category(admin, {"name": "x"}, j),
            lambda j: masters.update_settings(admin, {k: j for k in masters.SETTINGS}),
            lambda j: masters.upload_sub_heads(qs, self.wh["id"], j, j),
        ]
        for n, call in enumerate(calls):
            for j in JUNK:
                try:
                    call(j)
                except RuleError:
                    pass
                except Exception as e:                         # anything else would be a server error
                    self.fail("call %d with %r raised %r" % (n, j, e))


if __name__ == "__main__":
    import unittest
    unittest.main()
