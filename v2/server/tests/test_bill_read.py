"""Reading a supplier's bill from its text, with no outside service."""
import io
import unittest

from app import billread


def pdf_with(text: str) -> bytes:
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 800
    for ln in text.splitlines():
        c.drawString(50, y, ln)
        y -= 18
    c.save()
    return buf.getvalue()


class Reader(unittest.TestCase):
    def test_the_total_is_the_grand_total_not_the_subtotal(self):
        out = billread.parse_text("Sri Lakshmi Hardware\nPh 9876543210\nTax Invoice\nInvoice No: INV-204\nDate: 12-Dec-2026\n"
                                  "Binding wire 20 kg 1,000.00\nSub Total 1,000.00\nCGST 90.00\nSGST 90.00\nGrand Total Rs. 1,180.00\nRupees One Thousand One Hundred Eighty Only")
        self.assertEqual((out["vendor_name"], out["bill_no"], out["bill_date"], out["total"]), ("Sri Lakshmi Hardware", "INV-204", "2026-12-12", 1180.0))

    def test_indian_grouping_and_a_figure_on_the_next_line(self):
        self.assertEqual(billread.parse_text("Shop\nBill No. 77\nTotal Amount\n1,18,000.50")["total"], 118000.5)

    def test_a_future_or_missing_date_is_left_empty(self):
        out = billread.parse_text("Shop\nBill No 5\nDate 01/01/2099\nTotal 500")
        self.assertEqual((out["bill_date"], out["total"]), ("", 500.0))

    def test_handwritten_style_text_bare_number_and_two_digit_year(self):
        out = billread.parse_text("WELLDONE COPY CENTRE\nNo. 3163 Date 22-2-26\nAUTOMATic XEROx 25 1250\nTotal Rs. 12.50")
        self.assertEqual((out["bill_no"], out["bill_date"], out["total"]), ("3163", "2026-02-22", 12.5))

    def test_a_zero_read_as_the_letter_o_is_put_right(self):
        out = billread.parse_text("Sri Lakshmi Hardware\nBill No:204 Date: 12/12/2026\nBinding wire 20 kg 1,8O0\nTotal Rs.6,O00")
        self.assertEqual((out["bill_no"], out["total"], out["bill_date"]), ("204", 6000.0, "2026-12-12"))

    def test_nothing_found_is_a_plain_message(self):
        with self.assertRaises(billread.BillReadError):
            billread.parse_text("hello there")

    def test_a_pdf_with_text_is_read_and_a_photo_needs_the_browser(self):
        out = billread.read_bill(pdf_with("City Traders\nInvoice No: C-9\nDate: 03/12/2026\nNet Payable Rs. 4,250.00"), "application/pdf")
        self.assertEqual((out["bill_no"], out["total"], out["bill_date"]), ("C-9", 4250.0, "2026-12-03"))
        with self.assertRaises(billread.BillReadError):
            billread.read_bill(b"\xff\xd8", "image/jpeg")
        self.assertEqual(billread.read_bill(None, "image/jpeg", text="Shop\nBill No 3\nTotal 99")["total"], 99.0)


if __name__ == "__main__":
    unittest.main()
