"""WhatsApp numbers and switch-off."""
from app.labour import whatsapp


def test_number_is_made_international():
    assert whatsapp.number("98480 00101") == "919848000101"
    assert whatsapp.number("09848000101") == "919848000101"
    assert whatsapp.number("+91 98480-00101") == "919848000101"
    assert whatsapp.number("123") is None


def test_nothing_is_sent_until_it_is_set_up(monkeypatch):
    for k in ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_TEMPLATE"):
        monkeypatch.delenv(k, raising=False)
    assert whatsapp.send("9848000101", "hello") == 0


from app.domain.model import RuleError
from app.labour import dlr, home, pdf, reminders, work_orders as wo

from .test_dlr import Case, day


class ChangeRequests(Case):
    def test_return_blocks_confirm_until_corrected(self):
        e = self.entry()
        dlr.return_entry(self.as_("pm"), e["id"], {"remarks": "Count looks high"})
        o = dlr.day_view(self.as_("pm"), "cif", day())["rows"][0]["entries"][0]
        self.assertEqual(o["returned_note"], "Count looks high")
        with self.assertRaises(RuleError):
            dlr.confirm(self.as_("pm"), "cif", day())
        self.entry()
        out = dlr.confirm(self.as_("pm"), "cif", day(), {"remarks": "Checked on site"})
        self.assertIn("Checked on site", [c["remarks"] for c in out["comments"]])

    def test_return_needs_a_reason_and_an_open_day(self):
        e = self.entry()
        with self.assertRaises(RuleError):
            dlr.return_entry(self.as_("pm"), e["id"], {})
        dlr.confirm(self.as_("pm"), "cif", day())
        with self.assertRaises(RuleError):
            dlr.return_entry(self.as_("pm"), e["id"], {"remarks": "late"})

    def test_work_order_names_its_approver_and_prints(self):
        d = wo.get_work_order(self.as_("pm"), self.wo)
        self.assertFalse(d["approver"]["pending"])
        self.assertTrue(d["approver"]["name"])
        self.assertTrue(pdf.work_order_pdf(self.as_("pm"), self.wo)[0].startswith(b"%PDF"))

    def test_late_reminder_follows_the_set_time(self):
        self.conn.execute("INSERT INTO settings(company_id, key, value) VALUES ('c1','labour.dlr_entry_due','00:00')")
        out = reminders.run(self.conn, "late")
        self.assertEqual(len(out.get("messages", [])), 1)
        self.assertEqual(reminders.run(self.conn, "late").get("messages", []), [])

    def test_partner_sees_vendors_waiting(self):
        self.assertEqual(home.summary(self.as_("md"))["partner"]["vendor_approvals"], [])
