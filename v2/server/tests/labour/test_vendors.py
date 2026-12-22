"""Labour vendors: who adds and edits what, what each role is sent, and the checks on tax and bank details."""
from app import db
from app.core import Forbidden, NotFound
from app.domain.model import RuleError
from app.labour import access, masters, team, vendors

from .support import LabourCase

JUNK = [None, "", "abc", -1, 0, 1e300, -1e300, "1e400", "NaN", [], {}, [1, "x"], {"a": 1}, "9" * 400, True, "2026-13-45", "'; DROP TABLE x;--"]
TAX = {"pan": "abcde1234f", "tds_rate": 1, "tally_ledger_name": "Mandal Shuttering Works", "bank_account_name": "Mandal",
       "bank_account_no": "1234 5678 9012", "bank_ifsc": "hdfc0001234", "bank_name": "HDFC"}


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


class Vendors(LabourCase):
    def setUp(self):
        super().setUp()
        admin = self.as_("admin")
        for member, role in (("pm", "pm"), ("qs", "qs"), ("se1", "site_engineer")):
            team.set_team_member(admin, "cif", {"member_id": member, "role": role})
        for member, role in (("md", "managing_partner"), ("acc", "accounts"), ("ops", "viewer")):
            team.set_global_role(admin, {"member_id": member, "role": role, "on": True})
        self.trade = masters.add_work_head(self.as_("qs"), "cif", {"name": "Shuttering"})
        self.trade_id = next(n["id"] for n in masters.work_head_names(self.as_("md")) if n["name"] == "Shuttering")
        self.v = vendors.create_vendor(self.as_("qs"), {"name": "Mandal", "mobile": "+91 98480 00101", "contact_person": "S. Mandal", "trades": [self.trade_id]})

    # -- creating
    def test_new_vendor_gets_a_code_and_starts_incomplete(self):
        self.assertEqual((self.v["code"], self.v["status"], self.v["mobile"], self.v["trade_names"]), ("LV-0001", "incomplete", "9848000101", ["Shuttering"]))
        self.assertEqual(self.v["missing"], ["PAN", "TDS rate", "Tally ledger name"])
        self.assertEqual(vendors.create_vendor(self.as_("pm"), {"name": "Raju", "mobile": "9848000102"})["code"], "LV-0002")

    def test_accounts_is_told_about_a_new_vendor(self):
        note = db.row(self.conn, "SELECT text FROM notifications WHERE member_id='acc' ORDER BY id DESC LIMIT 1")
        self.assertIn("Mandal (LV-0001)", note["text"])

    def test_site_engineer_can_never_create_or_edit_a_vendor(self):
        se = self.as_("se1")
        with self.assertRaises(Forbidden):
            vendors.create_vendor(se, {"name": "New gang", "mobile": "9848000109"})
        with self.assertRaises(Forbidden):
            vendors.update_vendor(se, self.v["id"], {"name": "Renamed"})
        with self.assertRaises(Forbidden):
            vendors.update_vendor(se, self.v["id"], {"status": "active"})
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_vendors")["n"], 1)

    def test_site_engineer_is_given_only_a_pick_list(self):
        se = self.as_("se1")
        self.assertEqual(vendors.pick_list(se), [{"id": self.v["id"], "code": "LV-0001", "name": "Mandal"}])
        with self.assertRaises(Forbidden):
            vendors.list_vendors(se)
        with self.assertRaises(Forbidden):
            vendors.get_vendor(se, self.v["id"])

    def test_viewer_managing_partner_admin_and_outsider_cannot_add(self):
        for who in ("ops", "md", "admin", "out"):
            with self.assertRaises(Forbidden, msg=who):
                vendors.create_vendor(self.as_(who), {"name": "X", "mobile": "9848000105"})

    def test_checks_on_general_fields(self):
        qs = self.as_("qs")
        for bad in ({"name": "", "mobile": "9848000103"}, {"name": "X"}, {"name": "X", "mobile": "12345"}, {"name": "X", "mobile": "1234567890"},
                    {"name": "X", "mobile": "9848000103", "trades": ["nope"]}, {"name": "X", "mobile": "9848000103", "trades": "Shuttering"},
                    {"name": "mandal", "mobile": "09848000101"}):
            with self.assertRaises(RuleError, msg=bad):
                vendors.create_vendor(qs, bad)

    # -- who edits what
    def test_pm_and_qs_edit_general_fields_but_not_tax_bank_or_status(self):
        pm = self.as_("pm")
        self.assertEqual(vendors.update_vendor(pm, self.v["id"], {"address": "Kukatpally"})["address"], "Kukatpally")
        for field, value in (("pan", "ABCDE1234F"), ("tds_rate", 1), ("bank_account_no", "123456789"), ("tally_ledger_name", "X"), ("status", "active"), ("gst_registered", True)):
            with self.assertRaises(Forbidden, msg=field):
                vendors.update_vendor(pm, self.v["id"], {field: value})

    def test_accounts_completes_the_vendor_and_makes_it_active(self):
        acc = self.as_("acc")
        with self.assertRaises(RuleError) as e:
            vendors.update_vendor(acc, self.v["id"], {"status": "active"})
        self.assertIn("PAN", str(e.exception))
        out = vendors.update_vendor(acc, self.v["id"], dict(TAX, status="active"))
        self.assertEqual((out["status"], out["pan"], out["bank_ifsc"], out["bank_account_no"], out["tds_rate"], out["missing"]),
                         ("active", "ABCDE1234F", "HDFC0001234", "123456789012", 1.0, []))

    def test_gst_registered_vendor_needs_gstin_and_rate_matching_its_pan(self):
        acc = self.as_("acc")
        vendors.update_vendor(acc, self.v["id"], TAX)
        with self.assertRaises(RuleError):
            vendors.update_vendor(acc, self.v["id"], {"gst_registered": True, "status": "active"})
        with self.assertRaises(RuleError):
            vendors.update_vendor(acc, self.v["id"], {"gst_registered": True, "gstin": "36ZZZZZ9999Z1Z5", "gst_rate": 18})
        out = vendors.update_vendor(acc, self.v["id"], {"gst_registered": True, "gstin": "36abcde1234f1z5", "gst_rate": 18, "status": "active"})
        self.assertEqual((out["gstin"], out["gst_rate"], out["status"]), ("36ABCDE1234F1Z5", 18.0, "active"))
        out = vendors.update_vendor(acc, self.v["id"], {"gst_registered": False})
        self.assertEqual((out["gstin"], out["gst_rate"]), (None, None))

    def test_bad_tax_and_bank_values_are_refused(self):
        acc = self.as_("acc")
        for bad in ({"pan": "ABCDE12345"}, {"gst_registered": True, "gstin": "123"}, {"tds_rate": 101}, {"tds_rate": -1}, {"bank_ifsc": "HDFC1001234"},
                    {"bank_account_no": "12ab"}, {"bank_account_no": "123"}, {"status": "closed"}):
            with self.assertRaises(RuleError, msg=bad):
                vendors.update_vendor(acc, self.v["id"], bad)

    def test_pan_and_tally_ledger_are_unique_across_vendors(self):
        acc = self.as_("acc")
        vendors.update_vendor(acc, self.v["id"], TAX)
        other = vendors.create_vendor(self.as_("qs"), {"name": "Raju", "mobile": "9848000102"})
        with self.assertRaises(RuleError) as e:
            vendors.update_vendor(acc, other["id"], {"pan": "ABCDE1234F"})
        self.assertIn("LV-0001", str(e.exception))
        with self.assertRaises(RuleError):
            vendors.update_vendor(acc, other["id"], {"tally_ledger_name": "mandal shuttering works"})

    def test_blocked_vendor_leaves_the_pick_list(self):
        vendors.update_vendor(self.as_("acc"), self.v["id"], {"status": "blocked"})
        self.assertEqual(vendors.pick_list(self.as_("se1")), [])

    # -- what each role is sent
    def test_bank_details_go_only_to_accounts_and_the_managing_partner(self):
        vendors.update_vendor(self.as_("acc"), self.v["id"], TAX)
        for who in ("acc", "md"):
            self.assertEqual(vendors.get_vendor(self.as_(who), self.v["id"])["bank_account_no"], "123456789012", who)
        for who in ("pm", "qs", "ops", "admin"):
            sent = vendors.list_vendors(self.as_(who))
            self.assertEqual(keys(sent) & access.BANK_KEYS, set(), who)
            self.assertEqual(sent["vendors"][0]["pan"], "ABCDE1234F", who)

    def test_account_number_is_not_copied_into_the_log(self):
        vendors.update_vendor(self.as_("acc"), self.v["id"], TAX)
        payload = db.row(self.conn, "SELECT payload FROM events WHERE type='labour.vendor.changed' ORDER BY id DESC LIMIT 1")["payload"]
        self.assertNotIn("123456789012", payload)
        self.assertIn("ABCDE1234F", payload)

    def test_unknown_vendor(self):
        with self.assertRaises(NotFound):
            vendors.get_vendor(self.as_("pm"), "nope")

    def test_junk_input_is_refused_never_crashes(self):
        qs, acc = self.as_("qs"), self.as_("acc")
        calls = [
            lambda j: vendors.create_vendor(qs, {"name": j, "mobile": j, "contact_person": j, "address": j, "trades": j}),
            lambda j: vendors.update_vendor(qs, self.v["id"], {"name": j, "mobile": j, "contact_person": j, "address": j, "trades": j}),
            lambda j: vendors.update_vendor(acc, self.v["id"], {k: j for k in vendors.ACCOUNTS}),
            lambda j: vendors.update_vendor(acc, self.v["id"], {"bank_account_no": j}),
            lambda j: vendors.update_vendor(acc, self.v["id"], {"gst_registered": True, "gstin": j, "gst_rate": j}),
            lambda j: vendors.get_vendor(qs, j),
            lambda j: vendors.update_vendor(acc, j, {"status": "active"}),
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
