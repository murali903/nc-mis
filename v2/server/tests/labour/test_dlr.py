"""The DLR through the use-cases: who confirms, when the day locks, revisions R1 and R2, the report,
the register, the printed report and the timed notices."""
import datetime as dt
import io

from app import db
from app.core import Forbidden, NotFound
from app.domain.model import RuleError
from app.labour import access, attendance as att, dlr, masters, pdf, register as reg, reminders, team, vendors
from app.labour import work_orders as wo

from .support import LabourCase
from .test_attendance import JUNK, keys

TODAY = dt.date.today()
day = lambda n=0: (TODAY + dt.timedelta(days=n)).isoformat()


class Case(LabourCase):
    """Project CIF: pm, qs, se1, se2. Vendor Mandal (work order started three days ago, expected 12, Carpenter on
    daily wages allowed), entered by se1."""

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
        self.carp, self.helper = cats["Carpenter"], cats["Male helper"]
        self.vendor = vendors.create_vendor(qs, {"name": "Mandal", "mobile": "9848000101"})["id"]
        self.wo = self.order(self.vendor, self.wh, ["se1"])

    def order(self, vendor, wh, engineers):
        items = [{"basis": "prw", "sub_head_id": self.sub, "quantity": 100, "rate": 300}, {"basis": "nmr", "labour_category_id": self.carp, "quantity": 50, "rate": 900}]
        d = wo.create_draft(self.as_("qs"), {"site_id": "cif", "work_head_id": wh, "vendor_id": vendor, "wo_date": day(-3), "start_date": day(-3), "validity_months": 6,
                                             "expected_strength": 12, "weekly_advance_per_person": 1500, "sd_pct": 5, "in_charge_id": "pm", "items": items})
        w = wo.submit(self.as_("pm"), d["id"])["id"]
        wo.set_engineers(self.as_("pm"), w, {"member_ids": engineers})
        return w

    def second_vendor(self, engineers):
        wh = masters.add_work_head(self.as_("qs"), "cif", {"name": "Masonry"})["id"]
        v = vendors.create_vendor(self.as_("qs"), {"name": "Raju", "mobile": "9848000102"})["id"]
        self.sub = masters.add_sub_head(self.as_("qs"), wh, {"name": "Brick work", "unit": "cu m", "boq_quantity": 500})["sub_heads"][0]["id"]
        return self.order(v, wh, engineers)

    def entry(self, who="se1", wo_id=None, on=0, **over):
        b = {"site_id": "cif", "day": day(on), "wo_id": wo_id or self.wo, "activity_note": "Block A",
             "lines": [{"labour_category_id": self.carp, "prw_full": 8, "prw_half": 2}, {"labour_category_id": self.helper, "prw_full": 1}]}
        b.update(over)
        return att.save_entry(self.as_(who), b)

    def approved(self, on=0):
        e = self.entry(on=on)
        dlr.confirm(self.as_("pm"), "cif", day(on))
        return e


class Confirming(Case):
    def test_pm_confirms_in_one_step_and_the_day_locks(self):
        self.entry()
        v = dlr.day_view(self.as_("pm"), "cif", day())
        self.assertEqual((v["shown_status"], v["can"]["confirm"], v["can"]["confirm_blocked"]), ("awaiting", 1, None))
        v = dlr.confirm(self.as_("pm"), "cif", day())
        self.assertEqual((v["shown_status"], v["status_name"], v["confirmed_by"], v["can"]["confirm"]), ("approved", "Approved", ["Project Manager"], 0))
        self.assertTrue(v["approved_at"])
        with self.assertRaises(RuleError):
            self.entry()                                                 # locked: no direct change
        with self.assertRaises(RuleError):
            dlr.confirm(self.as_("pm"), "cif", day())                    # not twice
        with self.assertRaises(RuleError):
            att.set_no_work(self.as_("pm"), "cif", day(), {"reason": "rain"})

    def test_not_while_an_assigned_vendor_is_unfilled_and_no_labour_counts_as_filled(self):
        other = self.second_vendor(["se1"])
        self.entry()
        v = dlr.day_view(self.as_("pm"), "cif", day())
        self.assertEqual([(m["vendor"], m["engineer_name"]) for m in v["missing"]], [("Raju", "Shiva")])
        self.assertIn("Raju", v["can"]["confirm_blocked"])
        with self.assertRaises(RuleError):
            dlr.confirm(self.as_("pm"), "cif", day())
        self.entry(wo_id=other, no_labour=True, lines=[])
        self.assertEqual(dlr.confirm(self.as_("pm"), "cif", day())["shown_status"], "approved")

    def test_nothing_entered_means_nothing_to_confirm(self):
        with self.assertRaises(RuleError):
            dlr.confirm(self.as_("pm"), "cif", day())
        att.set_no_work(self.as_("pm"), "cif", day(), {"reason": "rain"})
        with self.assertRaises(RuleError):
            dlr.confirm(self.as_("pm"), "cif", day())

    def test_only_someone_up_the_engineers_line_confirms(self):
        self.entry()
        for who in ("se1", "se2", "qs", "acc", "out", "admin"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                dlr.confirm(self.as_(who), "cif", day())
        self.assertEqual(dlr.confirm(self.as_("ops"), "cif", day())["confirmed_by"], ["Lokesh"])      # the PM's boss may step in; his name is kept

    def test_two_bosses_each_confirm_their_own_engineers_and_the_day_locks_when_both_are_in(self):
        self.conn.execute("UPDATE members SET reports_to='ops' WHERE id='se2'")
        wo.set_engineers(self.as_("pm"), self.wo, {"member_ids": ["se1", "se2"]})
        self.entry("se1")
        v = dlr.day_view(self.as_("pm"), "cif", day())
        self.assertEqual(v["can"]["confirm_blocked"], None)                 # se2's gap is not the PM's to wait for
        v = dlr.confirm(self.as_("pm"), "cif", day())
        self.assertEqual((v["shown_status"], v["can"]["unconfirm"]), ("awaiting", 1))          # se2 has not entered: still open
        self.entry("se2", activity_note="Block B")
        v = dlr.day_view(self.as_("pm"), "cif", day())
        self.assertEqual((v["can"]["confirm"], v["shown_status"]), (0, "awaiting"))           # se2's entry is not the PM's
        with self.assertRaises(Forbidden):
            dlr.confirm(self.as_("pm"), "cif", day())
        self.assertEqual(dlr.waiting(self.as_("ops"))["days"][0]["entries"], 1)
        self.assertEqual(team.status(self.as_("ops"))["dlr_waiting"], 1)
        v = dlr.confirm(self.as_("ops"), "cif", day())                     # ops has no labour role, only the reporting line
        self.assertEqual((v["shown_status"], v["confirmed_by"]), ("approved", ["Lokesh", "Project Manager"]))
        self.assertEqual(v["rows"][0]["headcount"], 22)                    # the vendor's figure is the sum of both engineers
        self.assertEqual([e["activity_note"] for e in v["rows"][0]["entries"]], ["Block A", "Block B"])

    def test_a_confirmation_is_taken_back_while_the_day_is_open(self):
        self.conn.execute("UPDATE members SET reports_to='ops' WHERE id='se2'")
        wo.set_engineers(self.as_("pm"), self.wo, {"member_ids": ["se1", "se2"]})
        self.entry("se1")
        dlr.confirm(self.as_("pm"), "cif", day())
        with self.assertRaises(RuleError):
            self.entry("se1")                                           # confirmed: not changed directly
        self.assertEqual(dlr.unconfirm(self.as_("pm"), "cif", day())["can"]["confirm"], 1)
        self.entry("se1")
        with self.assertRaises(RuleError):
            dlr.unconfirm(self.as_("pm"), "cif", day())


class Report(Case):
    def test_figures_columns_shortfall_and_totals(self):
        self.entry(lines=[{"labour_category_id": self.carp, "prw_full": 6, "prw_half": 2, "nmr_full": 2}, {"labour_category_id": self.helper, "prw_full": 1}], nmr_purpose="Shifting")
        v = dlr.day_view(self.as_("qs"), "cif", day())
        r = v["rows"][0]
        self.assertEqual([c["name"] for c in v["categories"]], ["Carpenter", "Male helper"])
        self.assertEqual((r["vendor"], r["work_head"], r["number"], r["expected_strength"], r["headcount"], r["shortfall"]), ("Mandal", "Shuttering", "CIF/WO/001", 12, 11, 1))
        self.assertEqual((r["cells"][self.carp], r["man_days_prw"], r["man_days_nmr"], r["man_days"]), ({"prw": 7.0, "nmr": 2.0, "ot_hours": 0.0}, 8.0, 2.0, 10.0))
        self.assertEqual((v["totals"]["man_days"], v["totals"]["headcount"], v["entered_by"], r["notes"]), (10.0, 11, ["Shiva"], ["Block A"]))
        self.assertEqual(v["can"]["confirm"], 0)                            # the QS reads it; the PM confirms

    def test_provisional_vendors_come_under_their_own_heading(self):
        v2 = vendors.create_vendor(self.as_("qs"), {"name": "Raju", "mobile": "9848000102"})["id"]
        wh = masters.add_work_head(self.as_("qs"), "cif", {"name": "Masonry"})["id"]
        att.save_provisional(self.as_("se1"), {"site_id": "cif", "day": day(), "vendor_id": v2, "work_head_id": wh, "lines": [{"labour_category_id": self.helper, "prw_full": 3}]})
        with self.assertRaises(RuleError):                                   # T33: never under the PM's own name
            att.save_provisional(self.as_("pm"), {"site_id": "cif", "day": day(), "vendor_id": v2, "work_head_id": wh, "lines": [{"labour_category_id": self.helper, "prw_full": 3}]})
        self.entry()
        v = dlr.day_view(self.as_("pm"), "cif", day())
        self.assertEqual(([r["vendor"] for r in v["rows"]], [r["vendor"] for r in v["provisional_rows"]], v["totals"]["headcount"]), (["Mandal"], ["Raju"], 14))

    def test_who_may_open_it_and_no_money_in_it(self):
        self.entry()
        for who in ("pm", "qs", "md", "ops"):                                # ops: up the engineer's line
            v = dlr.day_view(self.as_(who), "cif", day())
            self.assertFalse(keys(v) & access.MONEY_KEYS, who)
        for who in ("se1", "se2", "out"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                dlr.day_view(self.as_(who), "cif", day())


class Revisions(Case):
    def change(self, who="se1", entry=None, reason="Two carpenters left at noon", **over):
        b = {"entry_id": entry or self.e["id"], "reason": reason, "activity_note": "Block A", "lines": [{"labour_category_id": self.carp, "prw_full": 6, "prw_half": 4}]}
        b.update(over)
        return dlr.request_revision(self.as_(who), b)

    def setUp(self):
        super().setUp()
        self.e = self.approved()

    def test_a_revision_waits_for_the_boss_and_the_old_figures_stay_in_force(self):
        r = self.change()
        self.assertEqual((r["revision_no"], r["status"], r["decider_name"]), (1, "pending", "Project Manager"))
        v = dlr.day_view(self.as_("pm"), "cif", day())
        self.assertEqual((v["shown_status"], v["rows"][0]["man_days"], v["revisions"][0]["can_decide"], v["can"]["revise"]), ("revision_pending", 10.0, True, False))
        with self.assertRaises(RuleError):
            self.change(reason="another")                                 # one at a time
        with self.assertRaises(Forbidden):
            dlr.decide_revision(self.as_("qs"), r["id"], True)
        v = dlr.decide_revision(self.as_("pm"), r["id"], True)
        self.assertEqual((v["status_name"], v["rows"][0]["man_days"], v["revision_no"]), ("Approved, R1", 8.0, 1))
        rev = v["revisions"][0]
        self.assertEqual((rev["status"], rev["entered_by_name"], rev["decided_by_name"], rev["before"]["lines"][0]["prw_full"], rev["after"]["lines"][0]["prw_full"]),
                         ("approved", "Shiva", "Project Manager", 8, 6))
        with self.assertRaises(RuleError):
            dlr.decide_revision(self.as_("pm"), r["id"], True)

    def test_twice_and_then_closed_for_good(self):
        dlr.decide_revision(self.as_("pm"), self.change()["id"], True)
        r2 = self.change(reason="Recount", lines=[{"labour_category_id": self.carp, "prw_full": 7}])
        self.assertEqual(r2["revision_no"], 2)
        v = dlr.decide_revision(self.as_("pm"), r2["id"], True)
        self.assertEqual((v["status_name"], v["can"]["revise"]), ("Approved, R2", False))
        with self.assertRaises(RuleError):
            self.change(reason="Third time", lines=[{"labour_category_id": self.carp, "prw_full": 9}])

    def test_returned_needs_remarks_changes_nothing_and_does_not_use_up_a_revision(self):
        r = self.change()
        with self.assertRaises(RuleError):
            dlr.decide_revision(self.as_("pm"), r["id"], False, "")
        v = dlr.decide_revision(self.as_("pm"), r["id"], False, "Check with the vendor first")
        self.assertEqual((v["status_name"], v["rows"][0]["man_days"], v["revisions"][0]["status"]), ("Approved", 10.0, "returned"))
        self.assertEqual(self.change()["revision_no"], 1)

    def test_reason_is_mandatory_and_something_must_change(self):
        for bad in ("", None, "   "):
            with self.assertRaises(RuleError):
                self.change(reason=bad)
        with self.assertRaises(RuleError):
            self.change(lines=[{"labour_category_id": self.carp, "prw_full": 8, "prw_half": 2}, {"labour_category_id": self.helper, "prw_full": 1}])

    def test_who_may_enter_one(self):
        for who in ("se2", "out", "acc", "md"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                self.change(who)
        r = self.change("pm")                                             # the PM's own revision still needs the separate approval (D10)
        self.assertEqual(dlr.day_view(self.as_("pm"), "cif", day())["shown_status"], "revision_pending")
        self.assertEqual(dlr.decide_revision(self.as_("pm"), r["id"], True)["revision_no"], 1)

    def test_only_an_approved_day_and_not_one_inside_a_payment_list(self):
        open_entry = self.entry(on=-1)
        with self.assertRaises(RuleError):
            self.change(entry=open_entry["id"])
        self.conn.execute("UPDATE lb_attendance_days SET locked_by_list_id='wk1' WHERE day=?", (day(),))
        with self.assertRaises(RuleError):
            self.change()

    def test_daily_wage_rules_hold_in_a_revision(self):
        with self.assertRaises(RuleError):
            self.change(lines=[{"labour_category_id": self.helper, "nmr_full": 2}], nmr_purpose="x")       # no manpower item for helpers
        with self.assertRaises(RuleError):
            self.change(lines=[{"labour_category_id": self.carp, "nmr_full": 2}])                          # purpose missing
        r = self.change(lines=[{"labour_category_id": self.carp, "nmr_full": 2}], nmr_purpose="Cleaning")
        self.assertEqual(dlr.decide_revision(self.as_("pm"), r["id"], True)["rows"][0]["man_days_nmr"], 2.0)


class Register(Case):
    def test_calendar_all_projects_and_missing(self):
        self.approved(on=-1)
        self.entry()
        c = reg.calendar(self.as_("md"), "cif", day()[:7])
        by = {d["day"]: d for d in c["days"]}
        self.assertEqual((by[day()]["shown_status"], by[day()]["headcount"], by[day()]["man_days"]), ("awaiting", 11, 10.0))
        if day(-1)[:7] == day()[:7]:
            self.assertEqual(by[day(-1)]["shown_status"], "approved")
        p = reg.all_projects(self.as_("md"), day())["projects"]
        self.assertEqual([(x["code"], x["shown_status"], x["headcount"], x["engineers_done"], x["engineers_pending"]) for x in p], [("CIF", "awaiting", 11, 1, 0)])
        y = reg.all_projects(self.as_("pm"), day(-1))["projects"][0]
        self.assertEqual((y["shown_status"], y["approved_by"]), ("approved", ["Project Manager"]))
        m = reg.missing(self.as_("md"))["missing"]
        self.assertEqual([x["day"] for x in m], [day(-2), day(-3)])           # yesterday is approved; today is not "past"

    def test_closed_to_site_engineers_and_outsiders(self):
        for who in ("se1", "out"):
            for call in (lambda c: reg.calendar(c, "cif", day()[:7]), lambda c: reg.all_projects(c, day()), reg.missing, lambda c: reg.monthly_xlsx(c, "cif", day()[:7]),
                         lambda c: pdf.dlr_pdf(c, "cif", day())):
                with self.assertRaises((Forbidden, NotFound), msg=who):
                    call(self.as_(who))

    def test_monthly_register_as_excel(self):
        from openpyxl import load_workbook
        self.approved()
        blob, name = reg.monthly_xlsx(self.as_("qs"), "cif", day()[:7])
        self.assertEqual(name, "Labour-register-CIF-" + day()[:7])
        ws = load_workbook(io.BytesIO(blob)).worksheets[0]
        rows = [[c.value for c in r] for r in ws.iter_rows()]
        self.assertEqual(rows[4][:4], ["Date", "Day", "Carpenter", "Male helper"])
        today_row = next(r for r in rows if r[0] == TODAY.strftime("%d-%m-%Y"))
        self.assertEqual(today_row[2:7] + [today_row[8]], [9, 1, 10, 0, 10, "Approved"])
        self.assertEqual(rows[-1][:3], ["Total", None, 9])
        empty, _ = reg.monthly_xlsx(self.as_("qs"), "cif", "2020-01")
        self.assertTrue(empty.startswith(b"PK"))

    def test_printed_report(self):
        from pypdf import PdfReader
        self.approved()
        blob, name = pdf.dlr_pdf(self.as_("md"), "cif", day())
        text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(blob)).pages)
        self.assertEqual(name, "DLR-CIF-" + day())
        for word in ("DAILY LABOUR REPORT", "Mandal", "Carpenter", "Project Manager", "Shiva", "Block A", "DEPLOYMENT CHECK"):
            self.assertIn(word, text)
        self.assertNotIn("Rs.", text)
        self.assertTrue(pdf.dlr_pdf(self.as_("md"), "cif", day(-1))[0].startswith(b"%PDF"))     # an empty day still prints

    def test_junk_never_breaks_it(self):
        pm, se = self.as_("pm"), self.as_("se1")
        e = self.approved()
        calls = [lambda j: dlr.day_view(pm, j, j), lambda j: dlr.day_view(pm, "cif", j), lambda j: dlr.confirm(pm, "cif", j), lambda j: dlr.unconfirm(pm, j, day()),
                 lambda j: dlr.request_revision(se, j if isinstance(j, dict) else {"entry_id": j, "reason": j, "lines": j}),
                 lambda j: dlr.request_revision(se, {"entry_id": e["id"], "reason": "r", "lines": j, "no_labour": j, "activity_note": j}),
                 lambda j: dlr.decide_revision(pm, j, True, j), lambda j: reg.calendar(pm, "cif", j), lambda j: reg.calendar(pm, j, day()[:7]), lambda j: reg.all_projects(pm, j),
                 lambda j: reg.monthly_xlsx(pm, "cif", j), lambda j: pdf.dlr_pdf(pm, "cif", j), lambda j: reminders.run(self.conn, j if isinstance(j, str) else "x")]
        for call in calls:
            for j in JUNK + ["2026-1", "2026-13", "abcd-ef", "9999-12"]:
                try:
                    call(j)
                except (RuleError, Forbidden, NotFound):
                    pass


class Notices(Case):
    def notes(self, who):
        return [r["text"] for r in db.rows(self.conn, "SELECT text FROM notifications WHERE member_id=? ORDER BY id", (who,))]

    def test_morning_reminder_goes_once_to_engineers_with_vendors_pending(self):
        self.assertEqual(reminders.run(self.conn, "entry"), {"job": "entry", "sent": 1, "ran": True})
        self.assertEqual(reminders.run(self.conn, "entry")["sent"], 0)             # called again: nobody is told twice
        self.assertEqual(self.notes("se1")[1:], ["Labour count pending for CIF on %s: Mandal" % day()])
        self.assertEqual(self.notes("se2"), [])                                    # nothing assigned to him

    def test_ten_o_clock_status_goes_to_pm_and_qs(self):
        self.entry()
        self.assertEqual(reminders.run(self.conn, "board")["sent"], 2)
        self.assertEqual(self.notes("qs")[-1], "DLR status for CIF today: 1 of 1 site engineers done, 0 pending")
        self.assertEqual(reminders.run(self.conn, "board")["sent"], 0)

    def test_daily_flags_missing_days_unconfirmed_days_and_old_provisional_entries(self):
        self.entry(on=-1)
        out = reminders.run(self.conn, "daily")
        self.assertEqual(out["sent"], 3)                                           # missing: pm and md; awaiting yesterday: pm
        self.assertTrue(any(t.startswith("Missing DLR on CIF: 3 past dates") for t in self.notes("md")))
        self.assertTrue(any("waiting for your confirmation" in t for t in self.notes("pm")))
        self.assertEqual(reminders.run(self.conn, "daily")["sent"], 0)
        self.assertEqual(reminders.run(self.conn, "nonsense")["ran"], False)
