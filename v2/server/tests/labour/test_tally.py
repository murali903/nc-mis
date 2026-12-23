"""Payments and the Tally import: reading the file, matching, the preview, posting, needs review, reversal,
roll back, the payables queue, the register that the "Record payment" buttons write to, and the home screen."""
import datetime as dt
import io

from app import db
from app.core import Forbidden
from app.domain.model import RuleError
from app.labour import bills, home, inbox, payments as pay, tally, team, vendors

from .test_bills import BillCase
from .test_dlr import day

DMY = lambda n=0: (dt.date.today() + dt.timedelta(days=n)).strftime("%d-%m-%Y")
HEAD = "Payment Date,Tally Voucher No,Party Ledger Name,Amount,Project Code,MIS Reference,Bank Reference,Narration"


def csv_file(*lines, head=HEAD) -> bytes:
    return ("\n".join((head,) + lines) + "\n").encode()


class Case(BillCase):
    """As in the bill tests: Mandal (Tally ledger "Mandal") has one work order on CIF. Accounts is `acc`."""

    def setUp(self):
        super().setUp()
        self.acc = self.as_("acc")

    def approved_advance(self, amount=5000):
        a = pay.request_advance(self.as_("pm"), {"wo_id": self.wo, "amount": amount, "reason": "Festival"})
        return pay.decide_advance(self.as_("md"), a["id"], True)

    def load(self, *lines, name="pay.csv"):
        return tally.confirm(self.as_("acc"), name, csv_file(*lines))

    def adv(self, advance_id):
        return db.row(self.conn, "SELECT * FROM lb_advances WHERE id=?", (advance_id,))


class ReadingTheFile(Case):
    def test_a_missing_column_or_a_wrong_kind_of_file_is_refused_outright(self):
        for name, blob in (("p.csv", b"Payment Date,Amount\n01-01-2026,5\n"), ("p.pdf", b"%PDF"), ("p.csv", b""), ("p.csv", csv_file()), ("p.xlsx", b"not a workbook")):
            with self.assertRaises(RuleError, msg=name):
                tally.preview(self.acc, name, blob)

    def test_one_bad_row_rejects_the_file_with_a_row_by_row_list(self):
        p = tally.preview(self.acc, "p.csv", csv_file("%s,V1,Mandal,5000,CIF,,," % DMY(), "31-02-2026,V2,Mandal,5000,CIF,,,", "%s,,Mandal,\"5,000\",,,," % DMY(),
                                                      "%s,V4,Mandal,10,CIF,,," % DMY(2)))
        self.assertFalse(p["ok"])
        self.assertEqual([e["row"] for e in p["errors"]], [3, 4, 5])
        self.assertEqual(len(p["errors"][1]["problems"]), 3)                                   # voucher, amount, project code
        self.assertIn("future", p["errors"][2]["problems"][0])
        with self.assertRaises(RuleError):
            self.load("31-02-2026,V2,Mandal,5000,CIF,,,")
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_tally_payments")["n"], 0)

    def test_an_excel_file_in_the_template_is_read_with_dates_and_numbers_as_cells(self):
        from openpyxl import load_workbook
        a = self.approved_advance()
        wb = load_workbook(io.BytesIO(tally.template_xlsx(self.acc)[0]))
        sh = wb.active
        self.assertEqual([c.value for c in sh[1]], list(tally.COLUMNS))
        sh.append([dt.datetime.combine(dt.date.today(), dt.time()), 4711, " mandal ", 5000, "cif", a["reference"].lower(), "UTR9", None])
        buf = io.BytesIO(); wb.save(buf)
        p = tally.preview(self.acc, "p.xlsx", buf.getvalue())
        self.assertEqual((p["ok"], len(p["matched"]), p["matched"][0]["voucher_no"], p["matched"][0]["pays"]), (True, 1, "4711", "Ad hoc advance %s" % a["reference"]))


class Matching(Case):
    def test_preview_posts_nothing_and_confirm_pays_what_matched(self):
        a = self.approved_advance(5000)
        b = self.approve(self.bill())                                                           # net 16,356
        lines = ("%s,V1,Mandal,5000,CIF,%s,UTR1," % (DMY(), a["reference"]),                    # by reference
                 "%s,V2,Mandal,10000,CIF,%s,UTR2," % (DMY(), b["number"]),                      # part of the bill, by reference
                 "%s,V3,Some Cement Co,90000,CIF,,," % DMY(),                                   # not a labour vendor
                 "%s,V4,Mandal,777,CIF,,," % DMY(),                                             # no reference, nothing for this amount
                 "%s,V1,Mandal,5000,CIF,%s,UTR1," % (DMY(), a["reference"]))                    # the first row again
        p = tally.preview(self.acc, "p.csv", csv_file(*lines))
        self.assertEqual((len(p["matched"]), len(p["review"]), len(p["ignored"]), len(p["duplicates"]), p["matched_amount"]), (2, 1, 1, 1, 15000.0))
        self.assertEqual(p["matched"][1]["pays"], "RA bill %s (part)" % b["number"])
        self.assertEqual((self.adv(a["id"])["status"], db.row(self.conn, "SELECT COUNT(*) n FROM lb_tally_imports")["n"]), ("approved", 0))
        r = self.load(*lines)
        self.assertEqual((r["matched"], r["review"], r["ignored"], r["duplicates"]), (2, 1, 1, 1))
        adv = self.adv(a["id"])
        self.assertEqual((adv["status"], float(adv["paid_amount"]), adv["pay_date"], adv["pay_ref"]), ("paid", 5000.0, day(), "UTR1 / Tally V1"))
        d = bills.get_bill(self.acc, b["id"])
        self.assertEqual((d["pay_status"], d["paid_amount"]), ("part", 10000.0))
        o = tally.overview(self.acc)
        self.assertEqual((len(o["review"]), o["imports"][0]["rows_matched"], o["imports"][0]["ignored_rows"][0]["note"]), (1, 2, "Not a labour vendor"))
        with self.assertRaisesRegex(RuleError, "Nothing in this file is new"):
            self.load(*lines[:3])

    def test_without_a_reference_only_one_exact_fit_on_that_project_matches(self):
        a = self.approved_advance(5000)
        self.assertEqual(len(tally.preview(self.acc, "p.csv", csv_file("%s,V1,Mandal,5000,CIF,,," % DMY()))["matched"]), 1)
        self.approved_advance(5000)                                                             # now two fit
        p = tally.preview(self.acc, "p.csv", csv_file("%s,V1,Mandal,5000,CIF,,," % DMY(), "%s,V2,Mandal,5000,XYZ,,," % DMY()))
        self.assertEqual([x["note"][:40] for x in p["review"]], ["No MIS reference, and more than one open", "No project has the code XYZ"])
        self.assertEqual(a["status"], "approved")

    def test_a_reference_that_is_wrong_paid_or_too_small_goes_to_review(self):
        a = self.approved_advance(5000)
        p = tally.preview(self.acc, "p.csv", csv_file("%s,V1,Mandal,5000.01,CIF,%s,," % (DMY(), a["reference"]), "%s,V2,Mandal,10,CIF,ADV/CIF/9999,," % DMY(),
                                                      "%s,V3,Mandal,3000,CIF,%s,," % (DMY(), a["reference"]), "%s,V4,Mandal,2500,CIF,%s,," % (DMY(), a["reference"])))
        self.assertEqual((len(p["matched"]), [x["row"] for x in p["review"]]), (1, [2, 3, 5]))    # row 4 pays 3,000; row 5 would pass what is left
        self.assertIn("more than the Rs. 2,000.00 still to be paid", p["review"][2]["note"])

    def test_a_weekly_payment_reference_written_with_a_slash_is_understood(self):
        self.assertEqual(tally._by_reference([{"reference": "WP/CIF/0051-03"}], "WP/CIF/0051/03")["reference"], "WP/CIF/0051-03")


class LedgerNameMissing(Case):
    def test_a_known_reference_waits_for_review_instead_of_being_ignored(self):
        a = self.approved_advance()
        ref = a["reference"]
        self.conn.execute("UPDATE lb_vendors SET tally_ledger_name=NULL")
        out = tally.preview(self.as_("acc"), "pay.csv", csv_file(",".join([DMY(), "V9", "Some Name", "5000", "CIF", ref, "U9", ""])))
        self.assertEqual((len(out["review"]), len(out["ignored"])), (1, 0))
        self.assertIn("Tally ledger name", out["review"][0]["note"])


class NeedsReview(Case):
    def setUp(self):
        super().setUp()
        self.a = self.approved_advance(5000)
        self.b = self.approve(self.bill())
        self.load("%s,V9,Mandal,12000,CIF,,UTR9," % DMY())
        self.p = tally.overview(self.acc)["review"][0]

    def test_split_between_payables_and_an_unapproved_payment_flagged_to_the_managing_partner(self):
        o = tally.overview(self.acc)
        self.assertEqual(sorted(x["reference"] for x in o["options"][self.vendor]["payables"]), sorted([self.a["reference"], self.b["number"]]))
        parts = [{"kind": "advance", "id": self.a["id"], "amount": 5000}, {"kind": "bill", "id": self.b["id"], "amount": 6000}]
        with self.assertRaisesRegex(RuleError, "add up"):
            tally.resolve(self.acc, self.p["id"], {"allocations": parts})
        with self.assertRaises(RuleError):
            tally.resolve(self.acc, self.p["id"], {"allocations": [dict(parts[0], amount=5001), parts[1]]})
        with self.assertRaises(Forbidden):
            tally.resolve(self.as_("pm"), self.p["id"], {"allocations": parts})
        o = tally.resolve(self.acc, self.p["id"], {"allocations": parts, "unapproved": [{"wo_id": self.wo, "amount": 1000}]})
        self.assertEqual(o["review"], [])
        new = db.row(self.conn, "SELECT * FROM lb_advances WHERE unapproved=1")
        self.assertEqual((new["status"], new["kind"], float(new["paid_amount"]), new["reference"]), ("paid", 2, 1000.0, "ADV/CIF/0002"))
        self.assertTrue(any("Unapproved payment" in r["text"] for r in db.rows(self.conn, "SELECT text FROM notifications WHERE member_id='md'")))
        self.assertEqual(pay.exposure(self.acc, self.wo)["outstanding"], 6000)                  # it is an advance like any other: the next bill recovers it
        self.assertEqual(bills.get_bill(self.acc, self.b["id"])["paid_amount"], 6000.0)

    def test_not_a_labour_payment_and_back_again(self):
        o = tally.not_labour(self.acc, self.p["id"], "Paid for scaffolding hire")
        self.assertEqual((o["review"], o["payments"][0]["status_name"]), ([], "Not a labour payment"))
        self.assertEqual(len(tally.reopen(self.acc, self.p["id"])["review"]), 1)

    def test_a_wrong_allocation_is_reversed_not_deleted_and_the_payment_waits_again(self):
        tally.resolve(self.acc, self.p["id"], {"allocations": [{"kind": "bill", "id": self.b["id"], "amount": 12000}]})
        al = tally.overview(self.acc)["payments"][0]["allocations"][0]
        with self.assertRaises(RuleError):
            tally.reverse(self.acc, al["id"], "")
        o = tally.reverse(self.acc, al["id"], "Meant for the other vendor")
        self.assertEqual((bills.get_bill(self.acc, self.b["id"])["paid_amount"], len(o["review"]), o["review"][0]["allocations"][0]["reversed"]), (0.0, 1, True))
        with self.assertRaises(RuleError):
            tally.reverse(self.acc, al["id"], "again")

    def test_a_payment_whose_advance_a_bill_has_recovered_cannot_be_reversed(self):
        tally.resolve(self.acc, self.p["id"], {"allocations": [{"kind": "advance", "id": self.a["id"], "amount": 5000}], "unapproved": [{"wo_id": self.wo, "amount": 7000}]})
        self.conn.execute("UPDATE lb_advances SET recovered_amount=5000 WHERE id=?", (self.a["id"],))
        al = [x for x in tally.overview(self.acc)["payments"][0]["allocations"] if x["reference"] == self.a["reference"]][0]
        with self.assertRaisesRegex(RuleError, "already been recovered"):
            tally.reverse(self.acc, al["id"], "wrong")


class RollBackAndRegister(Case):
    def test_only_the_administrator_rolls_back_and_the_file_can_then_be_imported_again(self):
        a = self.approved_advance(5000)
        line = "%s,V1,Mandal,5000,CIF,%s,UTR1," % (DMY(), a["reference"])
        imp = self.load(line)["import_id"]
        for who in ("acc", "md", "pm"):
            with self.assertRaises(Forbidden, msg=who):
                tally.rollback(self.as_(who), imp, "x")
        admin = self.as_("admin")
        with self.assertRaises(RuleError):
            tally.rollback(admin, imp, "")
        o = tally.rollback(admin, imp, "Wrong month's file")
        self.assertEqual((o["imports"][0]["status_name"], self.adv(a["id"])["status"], self.adv(a["id"])["paid_amount"]), ("Rolled back", "approved", None))
        with self.assertRaises(RuleError):
            tally.rollback(admin, imp, "again")
        self.assertEqual(self.load(line)["matched"], 1)

    def test_the_record_payment_buttons_write_to_the_same_register(self):
        a = self.approved_advance(5000)
        pay.mark_paid(self.acc, a["id"], {"pay_date": day(), "pay_ref": "UTR-A"})
        b = self.approve(self.bill())
        bills.mark_paid(self.acc, b["id"], {"pay_date": day(), "pay_ref": "UTR-B", "paid_amount": 100})
        rows = tally.overview(self.acc)["payments"]
        self.assertEqual(sorted((r["source"], r["mis_reference"], r["amount"], r["allocations"][0]["kind"]) for r in rows),
                         sorted([("screen", a["reference"], 5000.0, "advance"), ("screen", b["number"], 100.0, "bill")]))
        self.assertEqual(len(tally.preview(self.acc, "p.csv", csv_file("%s,V1,Mandal,5000,CIF,%s,," % (DMY(), a["reference"])))["review"]), 1)      # already paid by hand

    def test_a_part_paid_advance_keeps_its_balance_in_the_queue_and_a_reversed_bill_payment_leaves_the_earlier_one_standing(self):
        a = self.approved_advance(5000)
        self.load("%s,V1,Mandal,100,CIF,%s,UTR1," % (DMY(), a["reference"]))
        self.assertEqual([(r["reference"], r["amount"], r["part_paid"]) for r in tally.queue(self.acc)["rows"]], [(a["reference"], 4900.0, True)])
        self.assertEqual(len(tally.preview(self.acc, "p.csv", csv_file("%s,V2,Mandal,4900,CIF,,," % DMY()))["review"]), 1)      # a part paid item is never matched by amount alone
        b = self.approve(self.bill())
        self.load("%s,V3,Mandal,1000,CIF,%s,UTR3," % (DMY(), b["number"]), "%s,V4,Mandal,2000,CIF,%s,UTR4," % (DMY(), b["number"]))
        last = [p for p in tally.overview(self.acc)["payments"] if p["voucher_no"] == "V4"][0]["allocations"][0]
        tally.reverse(self.acc, last["id"], "Wrong bill")
        d = bills.get_bill(self.acc, b["id"])
        self.assertEqual((d["paid_amount"], d["pay_ref"]), (1000.0, "UTR3 / Tally V3"))

    def test_one_payment_keyed_by_hand_goes_through_the_same_matching(self):
        a = self.approved_advance(5000)
        body = {"vendor_id": self.vendor, "site_id": "cif", "pay_date": day(), "amount": 5000, "bank_reference": "CHQ 100"}
        for bad in (dict(body, amount=0), dict(body, pay_date=day(1)), dict(body, bank_reference=""), dict(body, vendor_id="nope"), dict(body, site_id=None)):
            with self.assertRaises(RuleError, msg=bad):
                tally.manual(self.acc, bad)
        r = tally.manual(self.acc, body)
        self.assertEqual((r["outcome"], self.adv(a["id"])["status"]), ("matched", "paid"))
        self.assertEqual(tally.manual(self.acc, dict(body, amount=123))["outcome"], "review")


class QueueAndHome(Case):
    def test_the_queue_lists_everything_approved_and_unpaid_and_exports_in_the_import_format(self):
        from openpyxl import load_workbook
        a = self.approved_advance(5000)
        b = self.approve(self.bill())
        r = bills.request_release(self.as_("pm"), {"wo_id": self.wo, "amount": 500, "reason": "Half"})
        bills.decide_release(self.as_("md"), r["id"], True)
        q = tally.queue(self.acc)
        self.assertEqual(sorted((x["type_name"], x["reference"], x["amount"]) for x in q["rows"]),
                         sorted([("Ad hoc advance", a["reference"], 5000.0), ("RA bill", b["number"], 16356.0), ("SD release", "SDR/CIF/0001", 500.0)]))
        self.assertEqual((q["total"], q["by_project"], q["can"]["import"]), (21856.0, [{"project_code": "CIF", "amount": 21856.0}], True))
        self.assertIn("bank_account_no", q["rows"][0])
        sh = load_workbook(io.BytesIO(tally.queue_xlsx(self.acc)[0])).active
        self.assertEqual([c.value for c in sh[2]][2:6], ["Mandal", 5000, "CIF", a["reference"]])
        for who in ("pm", "qs", "se1"):
            with self.assertRaises(Forbidden, msg=who):
                tally.queue(self.as_(who))
        with self.assertRaises(Forbidden):
            tally.queue_xlsx(self.as_("md"))
        self.assertFalse(tally.queue(self.as_("md"))["can"]["import"])

    def test_each_role_gets_its_own_part_of_the_home_screen(self):
        a = self.approved_advance(5000)
        self.load("%s,V1,Mandal,5000,CIF,%s,UTR1," % (DMY(), a["reference"]), "%s,V2,Mandal,10,CIF,,," % DMY())
        h = home.summary(self.acc)
        self.assertEqual((h["partner"], h["site"], h["engineer"]), (None, None, None))
        self.assertEqual((h["accounts"]["payables_count"], h["accounts"]["review_count"], h["accounts"]["last_import"]["rows_matched"]), (0, 1, 1))
        self.assertIn("Tally payments to review", [w["kind"] for w in inbox.waiting(self.acc)])
        md = home.summary(self.as_("md"))
        self.assertEqual((md["partner"]["advance_outstanding"], md["partner"]["advances"][0]["project_code"], md["accounts"]), (5000.0, "CIF", None))
        pm = home.summary(self.as_("pm"))
        self.assertEqual((pm["partner"], pm["site"]["dlr_today"][0]["status_name"], pm["site"]["watch"], pm["site"]["returned"]), (None, "Approved", [], []))
        b = self.bill()
        self.sheet(b)
        bills.submit(self.as_("qs"), b["id"])
        bills.send_back(self.as_("pm"), b["id"], "Check the column quantity")
        self.assertEqual([(x["kind"], x["remarks"]) for x in home.summary(self.as_("qs"))["site"]["returned"]], [("RA bill", "Check the column quantity")])
        se = home.summary(self.as_("se1"))
        self.assertEqual((se["partner"], se["site"], se["accounts"], se["engineer"][0]["project_code"], se["engineer"][0]["vendors"], se["engineer"][0]["filled"]), (None, None, None, "CIF", 1, 1))
        self.assertNotIn("Rs.", str(se))

    def test_the_watch_list_shows_work_orders_about_to_expire_and_nearly_fully_billed(self):
        self.approve(self.bill(qty=95))                                                         # 95 of 100 sq m
        w = home.summary(self.as_("pm"))["site"]["watch"]
        self.assertEqual((len(w), w[0]["why"]), (1, ["Column shuttering: 95% of the quantity is billed"]))
        rev = db.row(self.conn, "SELECT current_revision_id r FROM lb_work_orders WHERE id=?", (self.wo,))["r"]
        self.conn.execute("UPDATE lb_wo_revisions SET expiry_date=? WHERE id=?", (day(12), rev))
        self.assertEqual(home.summary(self.as_("pm"))["site"]["watch"][0]["why"][0], "Expires in 12 days")
