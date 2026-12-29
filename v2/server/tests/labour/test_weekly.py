"""Weekly billing of daily-wage vendors: the flag on the work order, the week's bill made with the payment list,
the list in two parts (advances and weekly bills), one approval for both, holds, returns, and the week-by-week statement."""
import datetime as dt

from app import db
from app.core import Forbidden
from app.domain.model import RuleError
from app.labour import access, bills, dlr, inbox, payments as pay, tally, team, vendors, weekly
from app.labour import work_orders as wo

from .test_dlr import Case, day


class WCase(Case):
    """Two vendors on CIF, both entered by se1 on three approved days.
    Mandal (billed weekly): 6 carpenters on piece rate and 2 on daily wages a day; daily wage Rs 900, SD 5%, TDS 1%.
    Raju (weekly advance as before): 8 carpenters and a helper a day; advance Rs 1,500 a person a week."""

    def setUp(self):
        super().setUp()
        admin = self.as_("admin")
        team.set_global_role(admin, {"member_id": "acc", "role": "accounts", "on": True})
        vendors.update_vendor(self.as_("acc"), self.vendor, {"pan": "ABCDE1234F", "tds_rate": 1, "tally_ledger_name": "Mandal"})
        self.raju = self.second_vendor(["se1"])
        for n in (-2, -1, 0):
            self.entry(on=n, lines=[{"labour_category_id": self.carp, "prw_full": 6, "nmr_full": 2}], nmr_purpose="Shifting props")
            self.entry(on=n, wo_id=self.raju, lines=[{"labour_category_id": self.carp, "prw_full": 8}, {"labour_category_id": self.helper, "prw_full": 1}])
            dlr.confirm(self.as_("pm"), "cif", day(n))
        weekly.set_weekly(self.as_("pm"), self.wo, {"on": True})

    def make(self):
        return pay.generate(self.as_("qs"), {"site_id": "cif", "period_to": day()})

    def bill_of(self, p):
        return next(r for r in p["rows"] if r["kind"] == "bill")


class TheFlag(WCase):
    def test_only_the_pm_switches_it_and_only_where_there_is_daily_wage_labour(self):
        for who in ("qs", "se1", "md", "acc"):
            with self.assertRaises(Forbidden, msg=who):
                weekly.set_weekly(self.as_(who), self.wo, {"on": False})
        d = wo.get_work_order(self.as_("pm"), self.wo)
        self.assertEqual((d["weekly_billing"], "weekly_billing" in d["actions"]), (True, True))
        self.assertFalse(weekly.set_weekly(self.as_("pm"), self.wo, {"on": False})["weekly_billing"])
        self.assertIn("Weekly billing from the daily labour reports switched off", [h["action"] for h in wo.get_work_order(self.as_("pm"), self.wo)["history"]])

    def test_a_draft_can_be_marked_and_cannot_be_issued_without_a_manpower_item(self):
        items = [{"basis": "prw", "sub_head_id": self.sub, "quantity": 10, "rate": 100}]
        wh = db.row(self.conn, "SELECT work_head_id w FROM lb_work_orders WHERE id=?", (self.raju,))["w"]
        v = db.row(self.conn, "SELECT vendor_id v FROM lb_work_orders WHERE id=?", (self.raju,))["v"]
        d = wo.create_draft(self.as_("qs"), {"site_id": "cif", "work_head_id": wh, "vendor_id": v, "wo_date": day(), "start_date": day(), "validity_months": 6, "expected_strength": 5,
                                             "weekly_advance_per_person": 0, "sd_pct": 5, "in_charge_id": "pm", "items": items, "weekly_billing": True})
        self.assertTrue(d["weekly_billing"])
        weekly.set_weekly(self.as_("pm"), d["id"], {"on": False})
        with self.assertRaisesRegex(RuleError, "no manpower item"):
            weekly.set_weekly(self.as_("pm"), d["id"], {"on": True})                        # piece rate only: nothing to bill from the daily labour reports
        wo.update_draft(self.as_("qs"), d["id"], {"weekly_billing": True})
        with self.assertRaisesRegex(RuleError, "add a manpower item"):
            wo.submit(self.as_("pm"), d["id"])
        self.assertFalse(wo.update_draft(self.as_("qs"), d["id"], {"weekly_billing": False})["weekly_billing"])


class TheList(WCase):
    def test_one_list_in_two_parts_an_advance_for_one_vendor_and_the_weeks_bill_for_the_other(self):
        p = self.make()
        self.assertEqual([(r["kind"], r["vendor"]) for r in p["rows"]], [("advance", "Raju"), ("bill", "Mandal")])
        a, b = p["rows"]
        self.assertEqual((a["man_days"], a["payable"]), (27.0, 6800.0))                    # 27 man-days / 6 x 1,500, to the nearest hundred
        # 3 days x 2 carpenters x Rs 900 = 5,400; SD 5% = 270; TDS 1% = 54; nothing for the piece rate men, who are measured
        self.assertEqual((b["bill_number"], b["man_days"], b["gross_amount"], b["sd_amount"], b["tds_amount"], b["net_payable"], b["payable"], b["payment_ref"]),
                         ("CIF/WO/001/RAB-1", 6.0, 5400.0, 270.0, 54.0, 5076.0, 5076.0, "CIF/WO/001/RAB-1"))
        self.assertEqual((p["advance_total"], p["bill_total"], p["list_total"]), (6800.0, 5076.0, 11876.0))
        self.assertEqual(pay.list_lists(self.as_("md"))["lists"][0]["list_total"], 11876.0)
        d = bills.get_bill(self.as_("qs"), b["bill_id"])
        self.assertEqual((d["status"], d["weekly_list"]["number"], d["dlr_only"], d["period_from"], d["period_to"], d["can"]["submit"], d["can"]["edit"]),
                         ("draft", "WP/CIF/0001", True, day(-3), day(), False, True))

    def test_the_lists_approvals_carry_the_bill_and_no_measurement_sheet_is_asked_for(self):
        p = self.make()
        b = self.bill_of(p)
        for step in (lambda: bills.submit(self.as_("qs"), b["bill_id"]), lambda: bills.delete_draft(self.as_("qs"), b["bill_id"])):
            with self.assertRaisesRegex(RuleError, "part of weekly payment list"):
                step()
        pay.pm_approve(self.as_("pm"), p["id"])
        self.assertEqual(bills.get_bill(self.as_("md"), b["bill_id"])["status"], "certified")
        with self.assertRaisesRegex(RuleError, "part of weekly payment list"):
            bills.approve(self.as_("md"), b["bill_id"])
        self.assertEqual([w["kind"] for w in inbox.waiting(self.as_("md"))], ["Weekly payment list"])          # the bill is not listed a second time
        p = pay.final_approve(self.as_("md"), p["id"])
        d = bills.get_bill(self.as_("acc"), b["bill_id"])
        self.assertEqual((d["status"], d["net_payable"], d["pay_status"], self.bill_of(p)["pay_status_name"]), ("approved", 5076.0, "unpaid", "To be paid"))
        adv = db.rows(self.conn, "SELECT reference, amount FROM lb_advances")
        self.assertEqual([(x["reference"], float(x["amount"])) for x in adv], [("WP/CIF/0001-01", 6800.0)])    # an advance for Raju only
        self.assertEqual(sorted((x["type_name"], x["reference"], x["amount"]) for x in tally.queue(self.as_("acc"))["rows"]),
                         [("RA bill", "CIF/WO/001/RAB-1", 5076.0), ("Weekly payment", "WP/CIF/0001-01", 6800.0)])
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_attendance_entries WHERE locked_by_bill_id=?", (b["bill_id"],))["n"], 3)

    def test_a_measured_quantity_typed_into_the_weekly_bill_brings_the_sheet_back(self):
        p = self.make()
        b = bills.get_bill(self.as_("qs"), self.bill_of(p)["bill_id"])
        prw = next(l for l in b["lines"] if l["basis"] == "prw")
        bills.update(self.as_("qs"), b["id"], {"lines": [{"id": prw["id"], "quantity": 10}]})
        self.assertEqual(self.bill_of(pay.get_list(self.as_("pm"), p["id"]))["gross_amount"], 8400.0)       # the list reads the bill as it stands
        with self.assertRaisesRegex(RuleError, "Bill CIF/WO/001/RAB-1: Attach the measurement book"):
            pay.pm_approve(self.as_("pm"), p["id"])

    def test_a_bill_row_can_only_be_held_and_a_held_bill_waits_for_next_week(self):
        p = self.make()
        b = self.bill_of(p)
        with self.assertRaises(RuleError):
            pay.update_row(self.as_("qs"), b["id"], {"hold": True})
        pay.pm_approve(self.as_("pm"), p["id"])
        p = pay.update_row(self.as_("md"), b["id"], {"hold": True, "hold_reason": "Dispute on the count", "actual_amount": 1})
        self.assertEqual((self.bill_of(p)["payable"], p["bill_total"], p["list_total"]), (0.0, 0.0, 6800.0))
        pay.final_approve(self.as_("md"), p["id"])
        d = bills.get_bill(self.as_("qs"), b["bill_id"])
        self.assertEqual((d["status"], d["weekly_list"], d["can"]["submit"]), ("draft", None, True))
        self.assertIn("Held in weekly payment list WP/CIF/0001", d["last_remarks"])
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_attendance_entries WHERE locked_by_bill_id IS NOT NULL")["n"], 0)

    def test_returning_regenerating_and_discarding_the_list(self):
        p = self.make()
        bid = self.bill_of(p)["bill_id"]
        pay.pm_approve(self.as_("pm"), p["id"])
        pay.send_back(self.as_("md"), p["id"], "Check Mandal's count")
        self.assertEqual(bills.get_bill(self.as_("qs"), bid)["status"], "draft")
        p = pay.regenerate(self.as_("qs"), p["id"])
        self.assertEqual((len(p["rows"]), self.bill_of(p)["bill_id"]), (2, bid))                           # the same bill, not a second one
        weekly.set_weekly(self.as_("pm"), self.wo, {"on": False})
        p = pay.regenerate(self.as_("qs"), p["id"])
        self.assertEqual([(r["kind"], r["vendor"]) for r in p["rows"]], [("advance", "Mandal"), ("advance", "Raju")])
        self.assertIsNone(bills.get_bill(self.as_("qs"), bid)["weekly_list"])
        weekly.set_weekly(self.as_("pm"), self.wo, {"on": True})
        p = pay.regenerate(self.as_("qs"), p["id"])
        self.assertEqual(self.bill_of(p)["bill_id"], bid)
        pay.discard(self.as_("qs"), p["id"])
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_bills")["n"], 1)                     # it was submitted once (with the list), so it is kept as a draft
        self.assertEqual(db.row(self.conn, "SELECT status, list_id FROM lb_bills WHERE id=?", (bid,))["list_id"], None)

    def test_a_list_nobody_took_further_takes_its_untouched_bill_with_it(self):
        p = self.make()
        pay.discard(self.as_("qs"), p["id"])
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_bills")["n"], 0)

    def test_an_ad_hoc_advance_is_recovered_in_the_weeks_bill(self):
        a = pay.request_advance(self.as_("pm"), {"wo_id": self.wo, "amount": 2000, "reason": "Festival"})
        pay.decide_advance(self.as_("md"), a["id"], True)
        pay.mark_paid(self.as_("acc"), a["id"], {"pay_date": day(), "pay_ref": "U"})
        b = self.bill_of(self.make())
        self.assertEqual((b["recovery_amount"], b["net_payable"]), (2000.0, 3076.0))

    def test_no_empty_list_and_a_week_without_labour_is_stepped_over(self):
        self.conn.execute("UPDATE lb_attendance_days SET status='open'")
        with self.assertRaisesRegex(RuleError, "nothing to pay"):
            self.make()
        self.conn.execute("DELETE FROM lb_payment_lists")                 # the application undoes the whole step when it is refused; here it is done by hand
        self.conn.execute("UPDATE lb_attendance_days SET status='approved'")
        self.conn.execute("""INSERT INTO lb_payment_lists(id, company_id, site_id, number, period_from, period_to, working_days, status, created_by, created_at, updated_at)
                             VALUES ('old', 'c1', 'cif', 'WP/CIF/0000', ?, ?, 6, 'approved', 'qs', '2026-01-01', '2026-01-01')""", (day(-40), day(-30)))
        pv = pay.preview(self.as_("qs"), "cif")
        self.assertEqual(pv["period_from"], day(-29))
        self.assertGreaterEqual(pv["period_to"], day(-2))                                                  # not the empty week that followed the old list


class Statement(WCase):
    def test_week_by_week_labour_bill_advance_paid_and_to_pay(self):
        p = self.make()
        pay.pm_approve(self.as_("pm"), p["id"])
        pay.final_approve(self.as_("md"), p["id"])
        s = weekly.statement(self.as_("pm"), self.wo)
        t = s["totals"]
        self.assertEqual((s["weekly_billing"], t["man_days"], t["gross_amount"], t["net_payable"], t["paid_amount"], t["payables_total"]), (True, 24.0, 5400.0, 5076.0, 0.0, 5076.0))
        self.assertEqual(sum(w["nmr_man_days"] for w in s["weeks"]), 6.0)
        self.assertEqual([b["number"] for w in s["weeks"] for b in w["bills"]], ["CIF/WO/001/RAB-1"])
        bills.mark_paid(self.as_("acc"), self.bill_of(p)["bill_id"], {"pay_date": day(), "pay_ref": "U", "paid_amount": 5000})
        t = weekly.statement(self.as_("md"), self.wo)["totals"]
        self.assertEqual((t["paid_amount"], t["payables_total"]), (5000.0, 76.0))
        r = weekly.statement(self.as_("pm"), self.raju)
        self.assertEqual((r["totals"]["amount"], r["totals"]["payables_total"], r["totals"]["gross_amount"]), (6800.0, 6800.0, 0.0))
        with self.assertRaises(Forbidden):
            weekly.statement(self.as_("se1"), self.wo)
        self.assertEqual(access.without_money(s)["totals"], {"man_days": 24.0})


class Documents(WCase):
    def test_the_printed_list_and_the_excel_carry_both_parts(self):
        import io
        from openpyxl import load_workbook
        from app.labour import pdf
        p = self.make()
        pay.pm_approve(self.as_("pm"), p["id"])
        pay.final_approve(self.as_("md"), p["id"])
        blob, name = pdf.payment_list_pdf(self.as_("acc"), p["id"])
        self.assertTrue(blob.startswith(b"%PDF") and name == "Payment-list-WP-CIF-0001")
        sh = load_workbook(io.BytesIO(pdf.payment_list_xlsx(self.as_("acc"), p["id"])[0])).active
        rows = [[c.value for c in r] for r in sh.iter_rows(min_row=6, max_row=7)]
        self.assertEqual([(r[0], r[9], r[16]) for r in rows], [("WP/CIF/0001-01", 6800, "Advance"), ("CIF/WO/001/RAB-1", 5076, "Weekly bill")])


class Backup(WCase):
    def test_a_bill_shows_the_attendance_behind_it_before_and_after_approval(self):
        p = self.make()
        bid = self.bill_of(p)["bill_id"]
        k = bills.get_bill(self.as_("qs"), bid)["backup"]
        self.assertEqual((k["days"], k["man_days"], k["ot_hours"], k["by_category"]), (3, 6.0, 0.0, [{"category": "Carpenter", "man_days": 6.0, "ot_hours": 0.0, "days": 3}]))
        self.assertEqual([(r["day"], r["category"], r["full_day"], r["man_days"], r["purpose"], r["entered_by_name"], r["confirmed_by_name"]) for r in k["rows"]],
                         [(day(n), "Carpenter", 2, 2.0, "Shifting props", "Shiva", "Project Manager") for n in (-2, -1, 0)])
        pay.pm_approve(self.as_("pm"), p["id"])
        pay.final_approve(self.as_("md"), p["id"])
        self.assertEqual(bills.get_bill(self.as_("acc"), bid)["backup"]["man_days"], 6.0)          # kept with the approved bill
        from app.labour import pdf
        self.assertTrue(pdf.bill_pdf(self.as_("md"), bid)[0].startswith(b"%PDF"))


class PaidOrNot(WCase):
    """After the list is approved: what is paid, what is not, cancelling what will not be paid, and the payments of a work order."""

    def setUp(self):
        super().setUp()
        p = self.make()
        pay.pm_approve(self.as_("pm"), p["id"])
        self.p = pay.final_approve(self.as_("md"), p["id"])
        self.adv = db.row(self.conn, "SELECT * FROM lb_advances")["id"]
        self.bid = self.bill_of(self.p)["bill_id"]

    def test_the_list_says_how_many_of_its_payments_are_made(self):
        s = lambda: pay.list_lists(self.as_("md"))["lists"][0]
        self.assertEqual((s()["pay_rows"], s()["pay_rows_paid"], s()["pay_state"], s()["unpaid_total"]), (2, 0, "unpaid", 11876.0))
        pay.mark_paid(self.as_("acc"), self.adv, {"pay_date": day(), "pay_ref": "U1"})
        self.assertEqual((s()["pay_rows_paid"], s()["pay_state"], s()["paid_total"], s()["unpaid_total"]), (1, "part", 6800.0, 5076.0))
        bills.mark_paid(self.as_("acc"), self.bid, {"pay_date": day(), "pay_ref": "U2"})
        self.assertEqual((s()["pay_rows_paid"], s()["pay_state"], s()["unpaid_total"]), (2, "full", 0.0))

    def test_accounts_or_the_managing_partner_cancels_an_unpaid_payment_with_a_reason(self):
        for who in ("pm", "qs", "se1"):
            with self.assertRaises(Forbidden, msg=who):
                pay.cancel_advance(self.as_(who), self.adv, "x")
        with self.assertRaises(RuleError):
            pay.cancel_advance(self.as_("acc"), self.adv, "")
        a = pay.cancel_advance(self.as_("acc"), self.adv, "Vendor left the site")
        self.assertEqual((a["status_name"], a["cancelled"], a["cancel_reason"], a["cancelled_by_name"]), ("Cancelled", True, "Vendor left the site", "Accounts"))
        with self.assertRaises(RuleError):
            pay.cancel_advance(self.as_("md"), self.adv, "again")
        with self.assertRaises(RuleError):
            pay.mark_paid(self.as_("acc"), self.adv, {"pay_date": day(), "pay_ref": "U"})
        row = next(r for r in pay.get_list(self.as_("md"), self.p["id"])["rows"] if r["kind"] == "advance")
        self.assertEqual((row["pay_status"], row["pay_status_name"], row["cancel_reason"], row["can_cancel"]), ("cancelled", "Cancelled", "Vendor left the site", False))
        self.assertEqual([x["reference"] for x in tally.queue(self.as_("acc"))["rows"]], ["CIF/WO/001/RAB-1"])           # out of the queue
        self.assertEqual(pay.exposure(self.as_("md"), self.raju)["committed"], 0)
        s = pay.list_lists(self.as_("md"))["lists"][0]
        self.assertEqual((s["pay_rows_cancelled"], s["pay_state"]), (1, "part"))
        self.assertTrue(any("cancelled the payment WP/CIF/0001-01" in r["text"] and "Vendor left the site" in r["text"] for r in db.rows(self.conn, "SELECT text FROM notifications WHERE member_id='md'")))
        from app.labour import home
        c = home.summary(self.as_("md"))["partner"]["cancelled"]
        self.assertEqual([(x["reference"], x["amount"], x["cancel_reason"], x["cancelled_by_name"]) for x in c], [("WP/CIF/0001-01", 6800.0, "Vendor left the site", "Accounts")])

    def test_the_balance_of_a_payment_paid_in_part_can_be_cancelled(self):
        pay.mark_paid(self.as_("acc"), self.adv, {"pay_date": day(), "pay_ref": "U1", "paid_amount": 6000})
        self.assertEqual(tally.queue(self.as_("acc"))["rows"][0]["amount"], 800.0)
        a = pay.cancel_advance(self.as_("md"), self.adv, "Settled at 6,000")
        self.assertEqual((a["status"], a["status_name"], a["advance_outstanding"]), ("paid", "Paid in part, balance cancelled", 6000.0))
        self.assertEqual([x["reference"] for x in tally.queue(self.as_("acc"))["rows"]], ["CIF/WO/001/RAB-1"])

    def test_every_payment_of_a_work_order_in_one_list_with_its_position(self):
        m = tally.work_order_money(self.as_("pm"), self.wo)
        self.assertEqual((m["payments"], m["summary"]["billed_total"], m["summary"]["to_pay"], m["summary"]["sd_outstanding"]), ([], 5400.0, 5076.0, 270.0))
        bills.mark_paid(self.as_("acc"), self.bid, {"pay_date": day(), "pay_ref": "U1", "paid_amount": 3000})
        self.load = None
        tally.manual(self.as_("acc"), {"vendor_id": self.vendor, "site_id": "cif", "pay_date": day(), "amount": 2076, "bank_reference": "CHQ 9", "mis_reference": "CIF/WO/001/RAB-1", "voucher_no": "V7"})
        m = tally.work_order_money(self.as_("md"), self.wo)
        self.assertEqual([(r["type_name"], r["reference"], r["amount"], r["paid_total"], r["source_name"]) for r in m["payments"]],
                         [("Bill payment", "CIF/WO/001/RAB-1", 3000.0, 3000.0, "Marked paid"), ("Bill payment", "CIF/WO/001/RAB-1", 2076.0, 5076.0, "Keyed by hand")])
        self.assertEqual((m["summary"]["paid_total"], m["summary"]["to_pay"], m["summary"]["wo_value"]), (5076.0, 0.0, 75000.0))
        pay.mark_paid(self.as_("acc"), self.adv, {"pay_date": day(), "pay_ref": "U2"})
        r = tally.work_order_money(self.as_("pm"), self.raju)
        self.assertEqual([(x["type_name"], x["reference"], x["amount"]) for x in r["payments"]], [("Weekly advance", "WP/CIF/0001-01", 6800.0)])
        self.assertEqual(r["summary"]["advance_outstanding"], 6800.0)
        with self.assertRaises(Forbidden):
            tally.work_order_money(self.as_("se1"), self.wo)

    def test_the_managing_partner_sees_what_is_unpaid_by_age(self):
        from app.labour import home
        u = home.summary(self.as_("md"))["partner"]["unpaid"]
        self.assertEqual((u["count"], u["buckets"][0], sorted(x["reference"] for x in u["oldest"])),
                         (2, {"label": "Up to 7 days", "count": 2, "amount": 11876.0}, ["CIF/WO/001/RAB-1", "WP/CIF/0001-01"]))
        self.conn.execute("UPDATE lb_advances SET decided_at='2026-01-01 00:00:00'")
        u = home.summary(self.as_("md"))["partner"]["unpaid"]
        self.assertEqual((u["buckets"][3]["count"], u["oldest"][0]["reference"]), (1, "WP/CIF/0001-01"))
