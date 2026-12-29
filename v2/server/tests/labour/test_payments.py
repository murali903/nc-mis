"""Weekly payment lists and advances (requirements section 7): the arithmetic, the period, who does what,
the limits on what can be paid, the ledger, and what nobody without the right may see."""
import datetime as dt
import io
from decimal import Decimal

from app import core, db
from app.core import Forbidden, NotFound
from app.domain.model import RuleError
from app.labour import access, attendance as att, dlr, inbox, payments as pay, pdf, team, vendors
from app.labour.rules import payments as pr

from .test_attendance import JUNK, keys
from .test_dlr import Case, day

D = dt.date


class Arithmetic(Case):
    def test_recommended_amount_is_the_requirements_example_and_rounds_to_a_hundred(self):
        self.assertEqual((pr.recommended(54, 6, 1500), pr.persons(54, 6)), (Decimal(13500), Decimal("9.00")))
        self.assertEqual([pr.recommended(m, 6, 1500) for m in (10, 10.5, 1, 0.5, 0)], [2500, 2600, 300, 100, 0])       # 2,500 / 2,625 / 250 / 125

    def test_periods_follow_the_payment_week_and_never_overlap_or_leave_a_gap(self):
        f = lambda last, first, today: pr.next_period(last, first, today, "friday")
        self.assertEqual(f(None, D(2026, 12, 8), D(2026, 12, 22)), (D(2026, 12, 8), D(2026, 12, 10)))        # first list: from the first labour to that Thursday
        self.assertEqual(f(D(2026, 12, 10), None, D(2026, 12, 22)), (D(2026, 12, 11), D(2026, 12, 17)))      # Friday to Thursday
        self.assertEqual(f(D(2026, 12, 17), None, D(2026, 12, 22)), (D(2026, 12, 18), D(2026, 12, 22)))      # the week is not over: up to today
        self.assertEqual(f(D(2026, 12, 15), None, D(2026, 12, 30)), (D(2026, 12, 16), D(2026, 12, 17)))      # an odd end is caught up at the next Thursday
        for bad in ((D(2026, 12, 22), None, D(2026, 12, 22)), (None, None, D(2026, 12, 22))):
            with self.assertRaises(RuleError):
                f(*bad)


class Lists(Case):
    """Mandal's work order: expected 12, weekly advance Rs 1,500 a person, value Rs 75,000. se1 enters 10 man-days a day."""

    def setUp(self):
        super().setUp()
        admin = self.as_("admin")
        team.set_global_role(admin, {"member_id": "acc", "role": "accounts", "on": True})
        for n in (-2, -1, 0):
            self.approved(on=n)                                            # 10 man-days each: carpenters 8 + 2 half, a helper
        self.pl = pay.generate(self.as_("qs"), {"site_id": "cif", "period_to": day()})

    def test_generated_from_approved_attendance(self):
        p = self.pl
        self.assertEqual((p["number"], p["status"], p["period_from"], p["period_to"], len(p["rows"])), ("WP/CIF/0001", "draft", day(-2), day(), 1))
        r = p["rows"][0]
        self.assertEqual((r["vendor"], r["number"], r["man_days"], r["persons"], r["rate_per_person"], r["recommended_amount"], r["actual_amount"], r["payment_ref"]),
                         ("Mandal", "CIF/WO/001", 30.0, 5.0, 1500.0, 7500.0, 7500.0, "WP/CIF/0001-01"))
        self.assertEqual((r["advance_outstanding"], r["paid_to_date"], r["wo_value"], p["list_total"]), (0.0, 0.0, 75000.0, 7500.0))

    def test_only_approved_days_count_and_the_rest_are_warned_about(self):
        pay.discard(self.as_("qs"), self.pl["id"])
        self.conn.execute("UPDATE lb_attendance_days SET status='open' WHERE day=?", (day(-1),))
        pv = pay.preview(self.as_("qs"), "cif")
        self.assertEqual((pv["period_from"], pv["unapproved_days"], pv["can_generate"]), (day(-2), [day(-1)], True))
        p = pay.generate(self.as_("qs"), {"site_id": "cif", "period_to": day()})
        self.assertEqual((p["number"], p["rows"][0]["man_days"], p["unapproved_days"]), ("WP/CIF/0002", 20.0, [day(-1)]))
        self.conn.execute("UPDATE lb_attendance_days SET status='approved' WHERE day=?", (day(-1),))
        self.assertEqual(pay.regenerate(self.as_("qs"), p["id"])["rows"][0]["man_days"], 30.0)          # the draft is worked out again

    def pay_up_to(self, on):
        pay.discard(self.as_("qs"), self.pl["id"])
        return pay.generate(self.as_("qs"), {"site_id": "cif", "period_to": day(on)})

    def approve(self, pl):
        pay.pm_approve(self.as_("pm"), pl["id"])
        return pay.final_approve(self.as_("md"), pl["id"])

    def test_a_day_approved_after_its_week_was_paid_comes_into_the_next_list_once(self):
        self.conn.execute("UPDATE lb_attendance_days SET status='open' WHERE day=?", (day(-2),))
        first = self.pay_up_to(-1)
        self.assertEqual(first["rows"][0]["man_days"], 10.0)
        self.approve(first)
        self.assertIsNone(self.conn.execute("SELECT locked_by_list_id FROM lb_attendance_days WHERE day=?", (day(-2),)).fetchone()[0])
        self.conn.execute("UPDATE lb_attendance_days SET status='approved' WHERE day=?", (day(-2),))
        second = pay.generate(self.as_("qs"), {"site_id": "cif", "period_to": day()})
        self.assertEqual(second["rows"][0]["man_days"], 20.0)                  # today's 10 and the late 10, not the 10 already paid

    def test_a_day_approved_between_generating_and_final_approval_is_not_lost(self):
        self.conn.execute("UPDATE lb_attendance_days SET status='open' WHERE day=?", (day(-2),))
        first = self.pay_up_to(-1)
        self.conn.execute("UPDATE lb_attendance_days SET status='approved' WHERE day=?", (day(-2),))
        self.approve(first)
        self.assertEqual(pay.generate(self.as_("qs"), {"site_id": "cif", "period_to": day()})["rows"][0]["man_days"], 20.0)

    def test_labour_attached_to_its_order_after_the_week_was_paid_is_paid_next(self):
        first = self.pay_up_to(-1)
        self.approve(first)
        day_id = self.conn.execute("SELECT id FROM lb_attendance_days WHERE day=?", (day(-2),)).fetchone()[0]
        # what attaching a provisional entry does: a work order entry appears on a day already paid
        self.conn.execute("UPDATE lb_attendance_lines SET prw_full=prw_full+2 WHERE rowid=(SELECT l.rowid FROM lb_attendance_lines l JOIN lb_attendance_entries e ON e.id=l.entry_id WHERE e.day_id=? LIMIT 1)", (day_id,))
        second = pay.generate(self.as_("qs"), {"site_id": "cif", "period_to": day()})
        self.assertEqual(second["rows"][0]["man_days"], 12.0)

    def test_nothing_is_paid_twice(self):
        first = self.pay_up_to(-1)
        self.assertEqual(first["rows"][0]["man_days"], 20.0)
        self.approve(first)
        self.assertEqual(pay.generate(self.as_("qs"), {"site_id": "cif", "period_to": day()})["rows"][0]["man_days"], 10.0)

    def test_one_list_at_a_time_and_the_next_starts_the_day_after(self):
        with self.assertRaises(RuleError):
            pay.generate(self.as_("qs"), {"site_id": "cif"})
        pay.pm_approve(self.as_("pm"), self.pl["id"])
        pay.final_approve(self.as_("md"), self.pl["id"])
        with self.assertRaises(RuleError):
            pay.generate(self.as_("qs"), {"site_id": "cif"})                # it already covers up to today
        self.assertIn("already covers", pay.preview(self.as_("qs"), "cif")["reason"])

    def test_amount_changes_need_remarks_and_a_hold_needs_a_reason(self):
        rid = self.pl["rows"][0]["id"]
        qs = self.as_("qs")
        for bad in ({"actual_amount": 5000}, {"actual_amount": 5000, "remarks": "  "}, {"hold": True}, {"actual_amount": -1, "remarks": "x"}, {"actual_amount": "abc", "remarks": "x"}):
            with self.assertRaises(RuleError, msg=bad):
                pay.update_row(qs, rid, bad)
        p = pay.update_row(qs, rid, {"actual_amount": 5000, "remarks": "Work was slow"})
        self.assertEqual((p["rows"][0]["actual_amount"], p["rows"][0]["payable"], p["list_total"]), (5000.0, 5000.0, 5000.0))
        p = pay.update_row(qs, rid, {"hold": True, "hold_reason": "Dispute on quality"})
        self.assertEqual((p["rows"][0]["payable"], p["list_total"], p["rows"][0]["pay_status_name"]), (0.0, 0.0, "On hold"))

    def test_the_route_qs_or_pm_prepares_pm_approves_managing_partner_gives_the_final_approval(self):
        lid, rid = self.pl["id"], self.pl["rows"][0]["id"]
        for who in ("qs", "md", "acc", "se1", "out"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                pay.pm_approve(self.as_(who), lid)
        with self.assertRaises(RuleError):
            pay.final_approve(self.as_("md"), lid)                          # not before the PM
        with self.assertRaises(Forbidden):
            pay.update_row(self.as_("md"), rid, {"actual_amount": 7000, "remarks": "x"})        # the partner edits only at final approval
        p = pay.pm_approve(self.as_("pm"), lid)
        self.assertEqual((p["status"], p["can"]["edit"], p["pm_approved_by_name"]), ("pm_approved", False, "Project Manager"))
        self.assertEqual([(w["kind"], w["number"], w["value"]) for w in inbox.waiting(self.as_("md"))], [("Weekly payment list", "WP/CIF/0001", 7500.0)])
        for who in ("pm", "qs", "acc"):
            with self.assertRaises(Forbidden, msg=who):
                pay.final_approve(self.as_(who), lid)
            with self.assertRaises(Forbidden, msg=who):
                pay.update_row(self.as_(who), rid, {"actual_amount": 1, "remarks": "x"})
        with self.assertRaises(RuleError):
            pay.send_back(self.as_("md"), lid, "")
        self.assertEqual(pay.send_back(self.as_("md"), lid, "Hold Mandal this week")["status"], "draft")
        pay.pm_approve(self.as_("pm"), lid)
        pay.update_row(self.as_("md"), rid, {"actual_amount": 7000, "remarks": "Rounded down"})
        p = pay.final_approve(self.as_("md"), lid)
        self.assertEqual((p["status"], p["approved_by_name"], p["rows"][0]["pay_status"], p["can"]["edit"], p["can"]["documents"]), ("approved", "Murali", "approved", False, True))
        for who, call in (("md", lambda c: pay.update_row(c, rid, {"actual_amount": 1, "remarks": "x"})), ("qs", lambda c: pay.regenerate(c, lid)), ("qs", lambda c: pay.discard(c, lid))):
            with self.assertRaises((RuleError, Forbidden)):
                call(self.as_(who))                                         # an approved list cannot be edited

    def test_final_approval_makes_advances_and_locks_the_days(self):
        pay.pm_approve(self.as_("pm"), self.pl["id"])
        pay.final_approve(self.as_("md"), self.pl["id"])
        led = pay.ledger(self.as_("pm"), self.wo)
        self.assertEqual([(a["kind_name"], a["reference"], a["amount"], a["status"]) for a in led["advances"]], [("Weekly list", "WP/CIF/0001-01", 7500.0, "approved")])
        self.assertEqual((led["paid_to_date"], led["advance_outstanding"], led["committed"]), (0.0, 0.0, 7500.0))        # only paid advances are outstanding
        e = db.row(self.conn, "SELECT e.id FROM lb_attendance_entries e JOIN lb_attendance_days d ON d.id=e.day_id WHERE d.day=?", (day(),))
        with self.assertRaises(RuleError):                                   # the day is inside an approved payment list
            dlr.request_revision(self.as_("se1"), {"entry_id": e["id"], "reason": "recount", "lines": [{"labour_category_id": self.carp, "prw_full": 6}]})

    def test_accounts_marks_it_paid_and_only_then_is_it_outstanding(self):
        pay.pm_approve(self.as_("pm"), self.pl["id"])
        pay.final_approve(self.as_("md"), self.pl["id"])
        aid = pay.ledger(self.as_("acc"), self.wo)["advances"][0]["id"]
        for who in ("pm", "md", "qs"):
            with self.assertRaises(Forbidden, msg=who):
                pay.mark_paid(self.as_(who), aid, {"pay_date": day(), "pay_ref": "UTR1"})
        for bad in ({"pay_date": day(), "pay_ref": ""}, {"pay_date": day(1), "pay_ref": "U"}, {"pay_date": day(), "pay_ref": "U", "paid_amount": 9000}, {"pay_ref": "U"}):
            with self.assertRaises(RuleError, msg=bad):
                pay.mark_paid(self.as_("acc"), aid, bad)
        a = pay.mark_paid(self.as_("acc"), aid, {"pay_date": day(), "pay_ref": "UTR 4471"})
        self.assertEqual((a["status"], a["paid_amount"], a["advance_outstanding"]), ("paid", 7500.0, 7500.0))
        with self.assertRaises(RuleError):
            pay.mark_paid(self.as_("acc"), aid, {"pay_date": day(), "pay_ref": "again"})
        p = pay.get_list(self.as_("acc"), self.pl["id"])
        self.assertEqual((p["rows"][0]["pay_status"], p["rows"][0]["pay_ref"], p["rows"][0]["paid_to_date"], p["rows"][0]["paid_pct"]), ("paid", "UTR 4471", 7500.0, 10.0))
        self.assertEqual([x["reference"] for x in vendors.get_vendor(self.as_("acc"), self.vendor)["payments"]], ["WP/CIF/0001-01"])

    def test_nothing_is_paid_beyond_the_work_order_value(self):
        rid = self.pl["rows"][0]["id"]
        pay.update_row(self.as_("qs"), rid, {"actual_amount": 80000, "remarks": "Festival"})       # value is 75,000
        with self.assertRaises(RuleError):
            pay.pm_approve(self.as_("pm"), self.pl["id"])
        pay.update_row(self.as_("qs"), rid, {"actual_amount": 70000, "remarks": "Festival"})
        pay.pm_approve(self.as_("pm"), self.pl["id"])
        pay.final_approve(self.as_("md"), self.pl["id"])
        with self.assertRaises(RuleError):                                   # 70,000 is committed though not yet paid
            pay.request_advance(self.as_("pm"), {"wo_id": self.wo, "amount": 6000, "reason": "Mobilisation"})
        self.assertEqual(pay.request_advance(self.as_("pm"), {"wo_id": self.wo, "amount": 5000, "reason": "Mobilisation"})["reference"], "ADV/CIF/0001")

    def test_ad_hoc_advance_pm_asks_managing_partner_decides(self):
        pm = self.as_("pm")
        for who in ("qs", "md", "acc", "se1", "out"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                pay.request_advance(self.as_(who), {"wo_id": self.wo, "amount": 5000, "reason": "Festival"})
        for bad in ({"wo_id": self.wo, "amount": 0, "reason": "x"}, {"wo_id": self.wo, "amount": 5000}, {"wo_id": self.wo, "amount": 5000, "reason": "x", "needed_by": "soon"}):
            with self.assertRaises(RuleError, msg=bad):
                pay.request_advance(pm, bad)
        a = pay.request_advance(pm, {"wo_id": self.wo, "amount": 5000, "reason": "Festival", "needed_by": day()})
        self.assertEqual((a["kind_name"], a["status"], a["reference"]), ("Ad hoc", "requested", "ADV/CIF/0001"))
        self.assertIn(("Labour advance", "ADV/CIF/0001", 5000.0), [(w["kind"], w["number"], w["value"]) for w in inbox.waiting(self.as_("md"))])
        with self.assertRaises(Forbidden):
            pay.decide_advance(pm, a["id"], True)
        with self.assertRaises(RuleError):
            pay.decide_advance(self.as_("md"), a["id"], False, "")           # a rejection says why
        with self.assertRaises(RuleError):
            pay.mark_paid(self.as_("acc"), a["id"], {"pay_date": day(), "pay_ref": "U"})        # not before it is approved
        self.assertEqual(pay.decide_advance(self.as_("md"), a["id"], True)["status"], "approved")
        with self.assertRaises(RuleError):
            pay.decide_advance(self.as_("md"), a["id"], False, "changed my mind")
        b = pay.request_advance(pm, {"wo_id": self.wo, "amount": 1000, "reason": "Urgent"})
        self.assertEqual(pay.decide_advance(self.as_("md"), b["id"], False, "Not this week")["status"], "rejected")
        self.assertEqual(pay.ledger(pm, self.wo)["committed"], 5000.0)       # the rejected one counts for nothing

    def test_documents_for_accounts_with_bank_details_only_for_those_who_may_see_them(self):
        from openpyxl import load_workbook
        from pypdf import PdfReader
        vendors.update_vendor(self.as_("acc"), self.vendor, {"bank_account_name": "S Mandal", "bank_account_no": "123456789012", "bank_ifsc": "HDFC0001234", "bank_name": "HDFC Bank"})
        with self.assertRaises(RuleError):
            pdf.payment_list_pdf(self.as_("acc"), self.pl["id"])             # printed after the final approval
        pay.pm_approve(self.as_("pm"), self.pl["id"])
        pay.final_approve(self.as_("md"), self.pl["id"])
        text = lambda who: "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.payment_list_pdf(self.as_(who), self.pl["id"])[0])).pages)
        acc_text = text("acc")
        for word in ("WEEKLY LABOUR PAYMENT LIST", "WP/CIF/0001-01", "Mandal", "7,500.00", "123456789012", "HDFC0001234", "Murali"):
            self.assertIn(word, acc_text)
        self.assertNotIn("123456789012", text("pm"))
        blob, name = pdf.payment_list_xlsx(self.as_("acc"), self.pl["id"])
        rows = [[c.value for c in r] for r in load_workbook(io.BytesIO(blob)).active.iter_rows()]
        self.assertEqual((name, rows[4][0], rows[5][0], rows[5][9], rows[5][13], rows[-1][9]), ("Payment-list-WP-CIF-0001", "Payment ref", "WP/CIF/0001-01", 7500, "123456789012", 7500))
        self.assertEqual(len([[c.value for c in r] for r in load_workbook(io.BytesIO(pdf.payment_list_xlsx(self.as_("qs"), self.pl["id"])[0])).active.iter_rows()][4]), 13)          # the twelve columns and "Type": no bank columns

    def test_site_engineers_and_outsiders_get_nothing(self):
        for who in ("se1", "se2", "out"):
            for call in (pay.list_lists, lambda c: pay.get_list(c, self.pl["id"]), lambda c: pay.preview(c, "cif"), lambda c: pay.ledger(c, self.wo),
                         lambda c: pay.generate(c, {"site_id": "cif"}), lambda c: pay.update_row(c, self.pl["rows"][0]["id"], {"hold": True, "hold_reason": "x"})):
                with self.assertRaises((Forbidden, NotFound), msg=who):
                    call(self.as_(who))
            self.assertEqual(inbox.waiting(self.as_(who)), [])
            self.assertFalse(team.status(self.as_(who))["can"]["pay"])
        self.assertEqual([p["number"] for p in pay.list_lists(self.as_("md"))["lists"]], ["WP/CIF/0001"])

    def test_closed_project_and_junk(self):
        pm, qs, md, acc = self.as_("pm"), self.as_("qs"), self.as_("md"), self.as_("acc")
        rid = self.pl["rows"][0]["id"]
        calls = [lambda j: pay.generate(qs, j if isinstance(j, dict) else {"site_id": j, "period_to": j}), lambda j: pay.get_list(pm, j), lambda j: pay.update_row(qs, j, {"hold": j}),
                 lambda j: pay.update_row(qs, rid, {"actual_amount": j, "remarks": j, "hold": j, "hold_reason": j}), lambda j: pay.pm_approve(pm, j), lambda j: pay.final_approve(md, j),
                 lambda j: pay.send_back(md, j, j), lambda j: pay.regenerate(qs, j), lambda j: pay.discard(qs, j), lambda j: pay.ledger(pm, j), lambda j: pay.preview(qs, j),
                 lambda j: pay.request_advance(pm, j if isinstance(j, dict) else {"wo_id": j, "amount": j, "reason": j, "needed_by": j}),
                 lambda j: pay.request_advance(pm, {"wo_id": self.wo, "amount": j, "reason": j, "needed_by": j}), lambda j: pay.decide_advance(md, j, True, j),
                 lambda j: pay.mark_paid(acc, j, {"pay_date": j, "pay_ref": j}), lambda j: pdf.payment_list_pdf(acc, j), lambda j: pdf.payment_list_xlsx(acc, j)]
        for call in calls:
            for j in JUNK:
                try:
                    call(j)
                except (RuleError, Forbidden, NotFound):
                    pass
        self.pl = pay.get_list(qs, self.pl["id"]) if db.row(self.conn, "SELECT 1 FROM lb_payment_lists WHERE id=?", (self.pl["id"],)) else pay.generate(qs, {"site_id": "cif", "period_to": day()})
        team.update_project(self.as_("admin"), "cif", {"status": "closed"})
        for call in (lambda: pay.pm_approve(pm, self.pl["id"]), lambda: pay.regenerate(qs, self.pl["id"]), lambda: pay.request_advance(pm, {"wo_id": self.wo, "amount": 100, "reason": "x"}),
                     lambda: pay.update_row(qs, self.pl["rows"][0]["id"], {"hold": True, "hold_reason": "x"})):
            with self.assertRaises(RuleError):
                call()
        self.assertFalse(keys(pay.get_list(pm, self.pl["id"])) & access.BANK_KEYS)
