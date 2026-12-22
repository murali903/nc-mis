"""The printed work order: it is produced, carries the right figures, and is not given to a Site Engineer."""
import datetime as dt
import io

from app.core import Forbidden, NotFound
from app.labour import masters, pdf, team, vendors
from app.labour import work_orders as wo

from .support import LabourCase


def text_of(blob: bytes) -> str:
    from pypdf import PdfReader
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(blob)).pages)


class WorkOrderPdf(LabourCase):
    def setUp(self):
        super().setUp()
        admin = self.as_("admin")
        for member, role in (("pm", "pm"), ("qs", "qs"), ("se1", "site_engineer")):
            team.set_team_member(admin, "cif", {"member_id": member, "role": role})
        team.set_limit(admin, {"member_id": "pm", "wo_limit": 500000})
        qs = self.as_("qs")
        wh = masters.add_work_head(qs, "cif", {"name": "Shuttering"})["id"]
        sub = masters.add_sub_head(qs, wh, {"name": "Column shuttering", "unit": "sq m", "boq_quantity": 1000})["sub_heads"][0]["id"]
        carp = next(c["id"] for c in masters.labour_categories(qs)["categories"] if c["name"] == "Carpenter")
        vendor = vendors.create_vendor(qs, {"name": "Mandal Shuttering Works", "mobile": "9848000101"})["id"]
        today = dt.date.today()
        self.draft = wo.create_draft(qs, {"site_id": "cif", "work_head_id": wh, "vendor_id": vendor, "wo_date": today.isoformat(), "start_date": today.isoformat(),
                                          "validity_months": 6, "expected_strength": 12, "weekly_advance_per_person": 1500, "sd_pct": 5, "in_charge_id": "pm",
                                          "terms": "Scaffolding by the company.",
                                          "items": [{"basis": "prw", "sub_head_id": sub, "quantity": 500, "rate": 310}, {"basis": "nmr", "hours_per_day": 8, "labour_category_id": carp, "quantity": 100, "rate": 950}]})

    def test_active_work_order_prints_with_its_figures(self):
        a = wo.submit(self.as_("pm"), self.draft["id"])
        wo.set_engineers(self.as_("pm"), a["id"], {"member_ids": ["se1"]})
        blob, name = pdf.work_order_pdf(self.as_("pm"), a["id"])
        self.assertTrue(blob.startswith(b"%PDF"))
        self.assertEqual(name, "Work-order-CIF-WO-001")
        try:
            body = text_of(blob)
        except ImportError:
            self.skipTest("pypdf is not installed here")
        for part in ("LABOUR WORK ORDER", "CIF/WO/001", "Mandal Shuttering Works", "Column shuttering", "Carpenter", "1,55,000.00", "95,000.00", "2,50,000.00",
                     "Two Lakh Fifty Thousand", "12 workers", "1,500.00", "5%", "Scaffolding by the company.", "R0", "Original work order"):
            self.assertIn(part, body)
        self.assertNotIn("not an approved work order", body)

    def test_a_draft_says_it_is_not_approved(self):
        blob, name = pdf.work_order_pdf(self.as_("qs"), self.draft["id"])
        self.assertEqual(name, "Work-order-DRAFT")
        try:
            self.assertIn("DRAFT: not an approved work order", text_of(blob))
        except ImportError:
            self.skipTest("pypdf is not installed here")

    def test_site_engineer_and_outsider_get_no_printed_work_order(self):
        a = wo.submit(self.as_("pm"), self.draft["id"])
        wo.set_engineers(self.as_("pm"), a["id"], {"member_ids": ["se1"]})
        with self.assertRaises(Forbidden):
            pdf.work_order_pdf(self.as_("se1"), a["id"])
        with self.assertRaises(NotFound):
            pdf.work_order_pdf(self.as_("out"), a["id"])


if __name__ == "__main__":
    import unittest
    unittest.main()
