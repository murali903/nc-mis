"""RA bills and security deposit: the computation, the three parts, the approval steps, what approval does
to advances, SD and the daily-wage entries, the final bill, SD release, and who may see and do what."""
import io
from decimal import Decimal as D

from app import db
from app.core import Forbidden, NotFound
from app.domain.model import RuleError
from app.labour import access, attendance as att, bills, dlr, inbox, masters, payments as pay, pdf, team, vendors, wo_revisions as rv
from app.labour import work_orders as wo
from app.labour.rules import bills as br

from .test_attendance import JUNK, keys
from .test_dlr import Case, day


class Arithmetic(Case):
    def test_the_requirements_example(self):
        c = br.compute(200000, 0, False, 5, 1, 150000, D(120000), 3000, False)
        self.assertEqual((c["sd_amount"], c["tds_amount"], c["net_payable"]), (10000, 2000, 65000))

    def test_recovery_defaults_to_everything_outstanding_but_never_below_a_zero_net(self):
        c = br.compute(100000, 0, False, 5, 1, 500000, None, 0, False)
        self.assertEqual((c["recovery_amount"], c["net_payable"]), (94000, 0))
        self.assertEqual(br.compute(100000, 0, False, 5, 1, 30000, None, 0, False)["recovery_amount"], 30000)
        for asked in (D(95000), D(600000), D(-1)):
            with self.assertRaises(RuleError):
                br.compute(100000, 0, False, 5, 1, 500000, asked, 0, False)
        final = br.compute(100000, 0, False, 5, 1, 500000, None, 0, True)          # the cap is lifted on a final bill
        self.assertEqual((final["recovery_amount"], final["net_payable"], final["recoverable_from_vendor"]), (500000, -406000, 406000))

    def test_gst_is_on_the_gross_only_when_registered(self):
        self.assertEqual(br.compute(100000, 18, True, 0, 0, 0, None, 0, False)["bill_total"], 118000)
        self.assertEqual(br.compute(100000, 18, False, 0, 0, 0, None, 0, False)["bill_total"], 100000)


class BillCase(Case):
    """Mandal's work order: 100 sq m at Rs 300, 50 Carpenter man-days at Rs 900 on daily wages. SD 5%.
    Accounts has given the vendor TDS 1%. Three approved days with 2 carpenters on daily wages each."""

    def setUp(self):
        super().setUp()
        admin = self.as_("admin")
        team.set_global_role(admin, {"member_id": "acc", "role": "accounts", "on": True})
        vendors.update_vendor(self.as_("acc"), self.vendor, {"pan": "ABCDE1234F", "tds_rate": 1, "tally_ledger_name": "Mandal"})
        for n in (-2, -1, 0):
            self.entry(on=n, lines=[{"labour_category_id": self.carp, "prw_full": 6, "nmr_full": 2}], nmr_purpose="Shifting props")
            dlr.confirm(self.as_("pm"), "cif", day(n))

    def bill(self, qty=40, **over):
        b = bills.create(self.as_("qs"), dict({"wo_id": self.wo, "period_to": day()}, **over))
        prw = next(l for l in b["lines"] if l["basis"] == "prw")
        return bills.update(self.as_("qs"), b["id"], {"lines": [{"id": prw["id"], "quantity": qty}]})

    def sheet(self, b, title="Abstract"):
        return bills.add_sheet(self.as_("qs"), b["id"], title, "mb.xlsx", b"PK-fake-sheet")

    def approve(self, b):
        self.sheet(b)
        bills.submit(self.as_("qs"), b["id"])
        bills.certify(self.as_("pm"), b["id"])
        return bills.approve(self.as_("md"), b["id"])

    def advance(self, amount=20000):
        a = pay.request_advance(self.as_("pm"), {"wo_id": self.wo, "amount": amount, "reason": "Mobilisation"})
        pay.decide_advance(self.as_("md"), a["id"], True)
        return pay.mark_paid(self.as_("acc"), a["id"], {"pay_date": day(), "pay_ref": "UTR1"})


class Bills(BillCase):
    def test_labour_approved_after_submission_asks_for_the_bill_to_be_returned(self):
        self.conn.execute("UPDATE lb_attendance_days SET status='open' WHERE day=?", (day(),))
        b = self.bill()
        self.sheet(b)
        bills.submit(self.as_("qs"), b["id"])
        self.conn.execute("UPDATE lb_attendance_days SET status='approved' WHERE day=?", (day(),))
        with self.assertRaisesRegex(RuleError, "Return the bill and submit it again"):
            bills.certify(self.as_("pm"), b["id"])
        bills.send_back(self.as_("pm"), b["id"], "new day approved")
        d = bills.submit(self.as_("qs"), b["id"])
        self.assertEqual(d["lines"][1]["quantity"], 6.0)

    def test_a_new_bill_is_filled_from_the_work_order_and_the_daily_labour_reports(self):
        b = bills.create(self.as_("qs"), {"wo_id": self.wo, "period_to": day()})
        self.assertEqual((b["number"], b["status"], b["period_from"], b["period_to"]), ("CIF/WO/001/RAB-1", "draft", day(-3), day()))
        self.assertEqual([(l["description"], l["unit"], l["rate"], l["quantity"], l["typed"]) for l in b["lines"]],
                         [("Column shuttering", "sq m", 300.0, 0.0, True), ("Carpenter (daily wage)", "man-day", 900.0, 6.0, False)])
        nmr = b["lines"][1]
        self.assertEqual((nmr["quantity_available"], [(x["day"], x["quantity"], x["purpose"]) for x in nmr["days"]][0]), (6.0, (day(-2), 2.0, "Shifting props")))
        b = bills.update(self.as_("qs"), b["id"], {"lines": [{"id": b["lines"][0]["id"], "quantity": 40}]})
        c = b["computation"]
        self.assertEqual((c["gross_amount"], c["sd_amount"], c["tds_amount"], c["recovery_amount"], c["net_payable"]), (17400.0, 870.0, 174.0, 0.0, 16356.0))
        self.assertEqual((b["lines"][0]["cumulative_quantity"], b["lines"][0]["balance_quantity"], b["position"]["work_this"]), (40.0, 60.0, 17400.0))

    def test_piece_rate_quantity_limits_and_daily_wage_only_downwards_with_a_remark(self):
        b = self.bill()
        prw, nmr = b["lines"][0]["id"], b["lines"][1]["id"]
        qs = self.as_("qs")
        for bad in ([{"id": prw, "quantity": 101}], [{"id": prw, "quantity": -1}], [{"id": nmr, "quantity": 7}], [{"id": nmr, "quantity": 4}], [{"id": nmr, "quantity": -1, "note": "x"}],
                    [{"id": "nope", "quantity": 1}], [{"id": prw, "quantity": "abc"}]):
            with self.assertRaises(RuleError, msg=bad):
                bills.update(qs, b["id"], {"lines": bad})
        b = bills.update(qs, b["id"], {"lines": [{"id": nmr, "quantity": 4, "note": "Two man-days disputed"}, {"id": prw, "quantity": 100}]})
        self.assertEqual((b["lines"][1]["quantity"], b["computation"]["gross_amount"]), (4.0, 33600.0))
        masters.update_settings(self.as_("admin"), {"billing_tolerance_pct": 5})
        self.assertEqual(bills.update(qs, b["id"], {"lines": [{"id": prw, "quantity": 105}]})["lines"][0]["quantity"], 105.0)       # within the tolerance

    def test_extra_items_and_debits_need_their_reasons(self):
        b = self.bill()
        qs = self.as_("qs")
        for bad in ({"extras": [{"description": "Scaffold shifting", "unit": "ls", "quantity": 1, "rate": 2000}]}, {"extras": [{"description": "x", "unit": "ls", "quantity": 0, "rate": 5, "note": "r"}]},
                    {"debits": [{"category": "fine", "amount": 100, "note": "x"}]}, {"debits": [{"category": "penalty", "amount": 100}]}, {"debits": [{"category": "penalty", "amount": 0, "note": "x"}]}):
            with self.assertRaises(RuleError, msg=bad):
                bills.update(qs, b["id"], bad)
        b = bills.update(qs, b["id"], {"extras": [{"description": "Scaffold shifting", "unit": "ls", "quantity": 1, "rate": 2000, "note": "Client changed the pour sequence"}],
                                         "debits": [{"category": "material_wastage", "amount": 500, "note": "Plywood damaged"}]})
        c = b["computation"]
        self.assertEqual((c["gross_amount"], c["debit_amount"], c["net_payable"], b["extras"][0]["amount"], b["debits"][0]["category_name"]), (19400.0, 500.0, 17736.0, 2000.0, "Material wastage"))

    def test_the_route_qs_or_pm_prepares_pm_certifies_managing_partner_approves(self):
        b = self.bill()
        with self.assertRaises(RuleError):
            bills.submit(self.as_("qs"), b["id"])                            # no measurement book
        self.sheet(b)
        for who in ("md", "acc", "se1", "out"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                bills.submit(self.as_(who), b["id"])
        s = bills.submit(self.as_("qs"), b["id"])
        self.assertEqual((s["status"], s["can"]["edit"]), ("submitted", False))
        self.assertEqual([(w["kind"], w["number"], w["value"]) for w in inbox.waiting(self.as_("pm"))], [("RA bill", "CIF/WO/001/RAB-1", 16356.0)])
        with self.assertRaises(RuleError):
            bills.update(self.as_("qs"), b["id"], {"remarks": "x"})
        with self.assertRaises(RuleError):
            bills.approve(self.as_("md"), b["id"])                           # not before the PM
        for who in ("qs", "md", "acc"):
            with self.assertRaises(Forbidden, msg=who):
                bills.certify(self.as_(who), b["id"])
        with self.assertRaises(RuleError):
            bills.send_back(self.as_("pm"), b["id"], "")
        self.assertEqual(bills.send_back(self.as_("pm"), b["id"], "Check bay 3")["status"], "draft")
        bills.submit(self.as_("qs"), b["id"])
        bills.certify(self.as_("pm"), b["id"])
        with self.assertRaises(Forbidden):
            bills.send_back(self.as_("pm"), b["id"], "second thoughts")      # it is with the partner now
        for who in ("pm", "qs", "acc"):
            with self.assertRaises(Forbidden, msg=who):
                bills.approve(self.as_(who), b["id"])
        d = bills.approve(self.as_("md"), b["id"])
        self.assertEqual((d["status"], d["approved_by_name"], d["pay_status"], d["net_payable"], d["can"]["edit"]), ("approved", "Murali", "unpaid", 16356.0, False))
        for call in (lambda: bills.update(self.as_("qs"), b["id"], {"remarks": "x"}), lambda: bills.approve(self.as_("md"), b["id"]), lambda: bills.delete_draft(self.as_("qs"), b["id"])):
            with self.assertRaises(RuleError):
                call()                                                      # an approved bill is never edited

    def test_approval_recovers_advances_retains_sd_and_locks_the_billed_daily_wage_entries(self):
        self.advance(10000)
        b = self.bill()
        self.assertEqual((b["computation"]["recovery_amount"], b["computation"]["net_payable"], b["position"]["advance_after"]), (10000.0, 6356.0, 0.0))
        b = bills.update(self.as_("qs"), b["id"], {"recovery_asked": 4000})
        d = self.approve(b)
        self.assertEqual((d["computation"]["recovery_amount"], d["net_payable"], d["recoveries"]), (4000.0, 12356.0, [{"reference": "ADV/CIF/0001", "amount": 4000.0}]))
        led = pay.ledger(self.as_("pm"), self.wo)
        self.assertEqual((led["advances"][0]["recovered_amount"], led["advance_outstanding"]), (4000.0, 6000.0))            # the rest carries to the next bill
        w = bills.for_work_order(self.as_("pm"), self.wo)
        self.assertEqual((w["sd_held"], w["sd_outstanding"], [x["number"] for x in w["bills"]]), (870.0, 870.0, ["CIF/WO/001/RAB-1"]))
        e = db.row(self.conn, "SELECT e.id FROM lb_attendance_entries e JOIN lb_attendance_days d ON d.id=e.day_id WHERE d.day=?", (day(),))
        with self.assertRaises(RuleError):                                   # billed daily wage can no longer be revised
            dlr.request_revision(self.as_("se1"), {"entry_id": e["id"], "reason": "recount", "lines": [{"labour_category_id": self.carp, "prw_full": 6}]})

    def test_the_next_bill_carries_the_previous_quantities_and_only_unbilled_daily_wage(self):
        self.approve(self.bill())
        self.conn.execute("UPDATE lb_bills SET period_to=?", (day(-1),))          # as if that bill had ended yesterday
        b = bills.create(self.as_("qs"), {"wo_id": self.wo, "period_to": day()})
        self.assertEqual((b["number"], b["period_from"]), ("CIF/WO/001/RAB-2", day()))
        prw, nmr = b["lines"]
        self.assertEqual((prw["previous_quantity"], prw["previous_amount"], prw["balance_quantity"], nmr["previous_quantity"], nmr["quantity"], nmr["quantity_available"]),
                         (40.0, 12000.0, 60.0, 6.0, 0.0, 0.0))
        with self.assertRaises(RuleError):
            bills.update(self.as_("qs"), b["id"], {"lines": [{"id": prw["id"], "quantity": 61}]})          # 40 + 61 is over the work order
        extra = [{"description": "Extra bay", "unit": "ls", "quantity": 1, "rate": 5000, "note": "Added by the client"}]
        with self.assertRaises(RuleError):
            bills.update(self.as_("qs"), b["id"], {"lines": [{"id": prw["id"], "quantity": -10}]})          # a bill cannot come to less than nothing
        b = bills.update(self.as_("qs"), b["id"], {"lines": [{"id": prw["id"], "quantity": -10}], "extras": extra})          # correcting an earlier over-measurement
        self.assertEqual((b["lines"][0]["cumulative_quantity"], b["computation"]["gross_amount"]), (30.0, 2000.0))
        with self.assertRaises(RuleError):
            bills.update(self.as_("qs"), b["id"], {"lines": [{"id": prw["id"], "quantity": -41}]})

    def test_one_open_bill_at_a_time_and_none_on_an_expired_or_inactive_work_order(self):
        b = self.bill()
        with self.assertRaises(RuleError):
            bills.create(self.as_("qs"), {"wo_id": self.wo, "period_to": day()})
        self.assertIn("not approved yet", bills.start_info(self.as_("qs"), self.wo)["reason"])
        self.assertEqual(bills.delete_draft(self.as_("qs"), b["id"]), {"ok": True})
        self.conn.execute("UPDATE lb_wo_revisions SET expiry_date=?", (day(-1),))
        with self.assertRaises(RuleError):
            bills.create(self.as_("qs"), {"wo_id": self.wo, "period_to": day()})
        rv.save_draft(self.as_("pm"), self.wo, {"validity_months": 24, "reason": "Extended"})          # a revision extends the validity
        rv.submit(self.as_("pm"), self.wo)
        self.assertEqual(bills.create(self.as_("qs"), {"wo_id": self.wo, "period_to": day()})["status"], "draft")

    def test_a_revision_waits_for_a_bill_in_approval_and_a_draft_bill_picks_up_the_new_rate(self):
        team.set_limit(self.as_("admin"), {"member_id": "pm", "wo_limit": 1000})
        team.set_limit(self.as_("admin"), {"member_id": "ops", "wo_limit": 10000000})
        b = self.bill()
        rv.save_draft(self.as_("pm"), self.wo, {"items": [{"basis": "prw", "sub_head_id": self.sub, "quantity": 100, "rate": 350},
                                                           {"basis": "nmr", "hours_per_day": 8, "labour_category_id": self.carp, "quantity": 50, "rate": 900}], "reason": "Rate"})
        rv.submit(self.as_("pm"), self.wo)
        self.sheet(b)
        bills.submit(self.as_("qs"), b["id"])
        with self.assertRaises(RuleError):
            rv.approve(self.as_("ops"), self.wo)                             # the bill is waiting for approval
        bills.send_back(self.as_("pm"), b["id"], "wait for the revision")
        rv.approve(self.as_("ops"), self.wo)
        d = bills.update(self.as_("qs"), b["id"], {"remarks": "after revision"})
        self.assertEqual((d["lines"][0]["rate"], d["lines"][0]["amount"]), (350.0, 14000.0))

    def test_apply_to_earlier_quantity_puts_a_rate_difference_line_on_the_next_bill_once(self):
        self.approve(self.bill())                                          # 40 sq m billed at 300
        self.conn.execute("UPDATE lb_bills SET period_to=?", (day(-1),))
        rv.save_draft(self.as_("pm"), self.wo, {"items": [{"basis": "prw", "sub_head_id": self.sub, "quantity": 100, "rate": 350},
                                                           {"basis": "nmr", "hours_per_day": 8, "labour_category_id": self.carp, "quantity": 50, "rate": 900}], "reason": "Rate", "apply_to_earlier": True})
        rv.submit(self.as_("pm"), self.wo)
        b = self.bill(qty=10)
        self.assertEqual([(x["quantity"], x["rate"], x["amount"]) for x in b["rate_differences"]], [(40.0, 50.0, 2000.0)])
        self.assertEqual(b["computation"]["gross_amount"], 5500.0)           # 10 x 350 + the difference of 2,000
        self.approve(b)
        self.conn.execute("UPDATE lb_bills SET period_to=?", (day(-1),))
        self.assertEqual(bills.create(self.as_("qs"), {"wo_id": self.wo, "period_to": day()})["rate_differences"], [])        # carried once only

    def test_gst_vendor_needs_the_invoice_and_gst_is_added(self):
        vendors.update_vendor(self.as_("acc"), self.vendor, {"gst_registered": True, "gstin": "36ABCDE1234F1Z5", "gst_rate": 18})
        b = self.bill()
        self.assertEqual((b["computation"]["gst_amount"], b["computation"]["bill_total"]), (3132.0, 20532.0))
        self.sheet(b)
        with self.assertRaises(RuleError):
            bills.submit(self.as_("qs"), b["id"])
        bills.update(self.as_("qs"), b["id"], {"vendor_invoice_no": "MSW/12", "vendor_invoice_date": day()})
        self.assertEqual(bills.submit(self.as_("qs"), b["id"])["status"], "submitted")

    def test_final_bill_closes_the_work_order_and_lifts_the_recovery_cap(self):
        self.advance(30000)
        b = self.bill(is_final=True)
        self.assertEqual((b["computation"]["recovery_amount"], b["computation"]["net_payable"], b["computation"]["recoverable_from_vendor"]), (30000.0, -13644.0, 13644.0))
        d = self.approve(b)
        self.assertEqual((d["pay_status"], d["pay_status_name"], wo.get_work_order(self.as_("pm"), self.wo)["status"]), ("owed", "Vendor owes money", "closed"))
        self.assertEqual(att.my_day(self.as_("se1"), "cif", day())["work_orders"], [])              # no more entry on a closed work order
        with self.assertRaises(RuleError):
            bills.create(self.as_("qs"), {"wo_id": self.wo, "period_to": day()})
        r = bills.request_release(self.as_("pm"), {"wo_id": self.wo, "amount": 870, "reason": "Defect period over"})      # only SD release remains
        self.assertEqual(r["reference"], "SDR/CIF/0001")

    def test_final_bill_always_recovers_everything_whatever_recovery_was_asked(self):
        self.advance(30000)
        b = self.bill(is_final=True)
        b = bills.update(self.as_("qs"), b["id"], {"recovery_asked": 100})
        self.assertEqual(b["computation"]["recovery_amount"], 30000.0)
        self.assertEqual(br.compute(100000, 0, False, 5, 1, 500000, D(10), 0, True)["recovery_amount"], 500000)

    def test_final_bill_waits_while_an_advance_is_asked_for_or_not_yet_paid(self):
        a = pay.request_advance(self.as_("pm"), {"wo_id": self.wo, "amount": 5000, "reason": "Festival"})
        b = self.bill(is_final=True)
        self.sheet(b)
        with self.assertRaisesRegex(RuleError, "waiting for approval"):
            bills.submit(self.as_("qs"), b["id"])
        pay.decide_advance(self.as_("md"), a["id"], True)
        with self.assertRaisesRegex(RuleError, "approved but not yet paid"):
            bills.submit(self.as_("qs"), b["id"])
        pay.mark_paid(self.as_("acc"), a["id"], {"pay_date": day(), "pay_ref": "U"})
        d = bills.submit(self.as_("qs"), b["id"])
        self.assertEqual((d["status"], d["computation"]["recovery_amount"]), ("submitted", 5000.0))

    def test_bill_date_cannot_be_in_the_future_and_a_payment_cannot_be_dated_before_the_approval(self):
        with self.assertRaisesRegex(RuleError, "future"):
            bills.create(self.as_("qs"), {"wo_id": self.wo, "period_to": day(), "doc_date": day(3)})
        b = self.bill()
        with self.assertRaisesRegex(RuleError, "future"):
            bills.update(self.as_("qs"), b["id"], {"doc_date": day(1)})
        d = self.approve(b)
        with self.assertRaisesRegex(RuleError, "before the bill was approved"):
            bills.mark_paid(self.as_("acc"), d["id"], {"pay_date": day(-5), "pay_ref": "U"})
        with self.assertRaisesRegex(RuleError, "The next bill can be started from"):
            bills.create(self.as_("qs"), {"wo_id": self.wo})

    def test_position_counts_extra_items_as_work_done(self):
        b = self.bill()
        b = bills.update(self.as_("qs"), b["id"], {"extras": [{"description": "Scaffold", "unit": "no", "quantity": 2, "rate": 500, "note": "As instructed"}]})
        self.assertEqual(b["position"]["work_this"], b["computation"]["gross_amount"])

    def test_an_entry_inside_an_approved_bill_says_so_when_someone_tries_to_revise_it(self):
        self.approve(self.bill())
        e = att.my_day(self.as_("se1"), "cif", day())["work_orders"][0]["entry"]
        with self.assertRaisesRegex(RuleError, "RA bill"):
            dlr.request_revision(self.as_("se1"), {"entry_id": e["id"], "reason": "x", "lines": []})

    def test_accounts_sees_what_is_approved_and_still_to_be_paid(self):
        a = pay.request_advance(self.as_("pm"), {"wo_id": self.wo, "amount": 5000, "reason": "Festival"})
        pay.decide_advance(self.as_("md"), a["id"], True)
        d = self.approve(self.bill())
        kinds = lambda who: sorted((x["kind"], x["number"]) for x in inbox.waiting(self.as_(who)))
        self.assertEqual(kinds("acc"), [("Advance to pay", "ADV/CIF/0001"), ("RA bill to pay", d["number"])])
        self.assertEqual([k for k in kinds("pm") if "to pay" in k[0]], [])
        pay.mark_paid(self.as_("acc"), a["id"], {"pay_date": day(), "pay_ref": "U"})
        bills.mark_paid(self.as_("acc"), d["id"], {"pay_date": day(), "pay_ref": "U"})
        self.assertEqual(kinds("acc"), [])

    def test_accounts_records_payments_part_then_full(self):
        d = self.approve(self.bill())
        acc_ = self.as_("acc")
        for who in ("pm", "md", "qs"):
            with self.assertRaises(Forbidden, msg=who):
                bills.mark_paid(self.as_(who), d["id"], {"pay_date": day(), "pay_ref": "U"})
        for bad in ({"pay_date": day(), "pay_ref": ""}, {"pay_date": day(1), "pay_ref": "U"}, {"pay_date": day(), "pay_ref": "U", "paid_amount": 20000}):
            with self.assertRaises(RuleError, msg=bad):
                bills.mark_paid(acc_, d["id"], bad)
        p = bills.mark_paid(acc_, d["id"], {"pay_date": day(), "pay_ref": "UTR-1", "paid_amount": 10000})
        self.assertEqual((p["pay_status"], p["paid_amount"]), ("part", 10000.0))
        p = bills.mark_paid(acc_, d["id"], {"pay_date": day(), "pay_ref": "UTR-2"})
        self.assertEqual((p["pay_status"], p["paid_amount"]), ("paid", 16356.0))
        with self.assertRaises(RuleError):
            bills.mark_paid(acc_, d["id"], {"pay_date": day(), "pay_ref": "UTR-3"})
        self.assertEqual(pay.ledger(self.as_("pm"), self.wo)["paid_to_date"], 16356.0)             # counts towards "paid against work order value"

    def test_sd_release_pm_asks_managing_partner_decides_accounts_pays(self):
        self.approve(self.bill())                                          # SD held 870
        pm = self.as_("pm")
        for who in ("qs", "md", "acc", "se1"):
            with self.assertRaises((Forbidden, NotFound), msg=who):
                bills.request_release(self.as_(who), {"wo_id": self.wo, "amount": 100, "reason": "x"})
        for bad in ({"wo_id": self.wo, "amount": 871, "reason": "x"}, {"wo_id": self.wo, "amount": 0, "reason": "x"}, {"wo_id": self.wo, "amount": 100}):
            with self.assertRaises(RuleError, msg=bad):
                bills.request_release(pm, bad)
        r = bills.request_release(pm, {"wo_id": self.wo, "amount": 500, "reason": "Half released on handing over"})
        with self.assertRaises(RuleError):
            bills.request_release(pm, {"wo_id": self.wo, "amount": 400, "reason": "more"})          # 500 is already asked for
        self.assertIn(("SD release", "SDR/CIF/0001", 500.0), [(w["kind"], w["number"], w["value"]) for w in inbox.waiting(self.as_("md"))])
        with self.assertRaises(Forbidden):
            bills.decide_release(pm, r["id"], True)
        with self.assertRaises(RuleError):
            bills.decide_release(self.as_("md"), r["id"], False, "")
        self.assertEqual(bills.decide_release(self.as_("md"), r["id"], True)["status"], "approved")
        with self.assertRaises(Forbidden):
            bills.mark_release_paid(pm, r["id"], {"pay_date": day(), "pay_ref": "U"})
        self.assertEqual(bills.mark_release_paid(self.as_("acc"), r["id"], {"pay_date": day(), "pay_ref": "UTR-9"})["status"], "paid")
        w = bills.for_work_order(pm, self.wo)
        self.assertEqual((w["sd_held"], w["sd_released"], w["sd_outstanding"]), (870.0, 500.0, 370.0))

    def test_measurement_sheets_are_versioned_and_never_replaced(self):
        b = self.bill()
        self.sheet(b)
        d = bills.add_sheet(self.as_("qs"), b["id"], "abstract", "mb-corrected.xlsx", b"PK-second")
        self.assertEqual([(s["title"], s["version"], s["current"]) for s in d["sheets"]], [("abstract", 2, True), ("Abstract", 1, False)])
        blob, name = bills.sheet_file(self.as_("md"), d["sheets"][1]["id"])
        self.assertEqual((blob, name), (b"PK-fake-sheet", "mb.xlsx"))
        for bad in (("x", "virus.exe", b"x"), ("x", "mb.xlsx", b"")):
            with self.assertRaises(RuleError):
                bills.add_sheet(self.as_("qs"), b["id"], *bad)
        with self.assertRaises((Forbidden, NotFound)):
            bills.sheet_file(self.as_("se1"), d["sheets"][0]["id"])

    def test_the_printed_bill(self):
        from pypdf import PdfReader
        d = self.approve(self.bill())
        blob, name = pdf.bill_pdf(self.as_("acc"), d["id"])
        text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(blob)).pages)
        self.assertEqual(name, "RA-bill-CIF-WO-001-RAB-1")
        for word in ("RUNNING ACCOUNT BILL", "CIF/WO/001/RAB-1", "Column shuttering", "17,400.00", "870.00", "174.00", "16,356.00", "Murali", "SD outstanding"):
            self.assertIn(word, text)

    def test_site_engineers_and_outsiders_get_nothing_and_junk_never_breaks_it(self):
        b = self.bill()
        for who in ("se1", "se2", "out"):
            for call in (bills.list_bills, lambda c: bills.get_bill(c, b["id"]), lambda c: bills.for_work_order(c, self.wo), lambda c: bills.start_info(c, self.wo),
                         lambda c: bills.create(c, {"wo_id": self.wo}), lambda c: pdf.bill_pdf(c, b["id"])):
                with self.assertRaises((Forbidden, NotFound), msg=who):
                    call(self.as_(who))
            self.assertEqual(inbox.waiting(self.as_(who)), [])
        self.assertFalse(keys(bills.get_bill(self.as_("pm"), b["id"])) & access.BANK_KEYS)
        qs, pm, md, ac = self.as_("qs"), self.as_("pm"), self.as_("md"), self.as_("acc")
        calls = [lambda j: bills.create(qs, j if isinstance(j, dict) else {"wo_id": j, "period_to": j, "doc_date": j}), lambda j: bills.get_bill(pm, j),
                 lambda j: bills.update(qs, b["id"], {"lines": j, "extras": j, "debits": j}), lambda j: bills.update(qs, b["id"], {"period_to": j, "doc_date": j, "recovery_asked": j, "is_final": j}),
                 lambda j: bills.update(qs, b["id"], {"lines": [{"id": b["lines"][0]["id"], "quantity": j, "note": j}]}),
                 lambda j: bills.update(qs, b["id"], {"extras": [{"description": j, "unit": j, "quantity": j, "rate": j, "note": j}], "debits": [{"category": j, "amount": j, "note": j}]}),
                 lambda j: bills.submit(qs, j), lambda j: bills.certify(pm, j), lambda j: bills.approve(md, j), lambda j: bills.send_back(pm, j, j), lambda j: bills.mark_paid(ac, j, {"pay_date": j}),
                 lambda j: bills.add_sheet(qs, b["id"], j, j if isinstance(j, str) else "a.xlsx", b"x"), lambda j: bills.sheet_file(pm, j), lambda j: bills.for_work_order(pm, j),
                 lambda j: bills.request_release(pm, j if isinstance(j, dict) else {"wo_id": j, "amount": j, "reason": j}), lambda j: bills.request_release(pm, {"wo_id": self.wo, "amount": j, "reason": j}),
                 lambda j: bills.decide_release(md, j, True, j), lambda j: bills.mark_release_paid(ac, j, {"pay_date": j}), lambda j: pdf.bill_pdf(pm, j), lambda j: bills.delete_draft(qs, j),
                 lambda j: rv.save_draft(pm, self.wo, j if isinstance(j, dict) else {"items": j, "validity_months": j, "reason": j, "apply_to_earlier": j}), lambda j: rv.approve(md, j, j)]
        for call in calls:
            for j in JUNK:
                try:
                    call(j)
                except (RuleError, Forbidden, NotFound):
                    pass
