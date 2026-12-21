"""Read a supplier's bill without any outside service.

A PDF with printed text is read here with pypdf. For a photo, the browser reads the text on the phone or
computer and sends that text; both go through the same parser. Nothing is saved from here: the form is filled
with the answer and a person checks it before it is recorded.
"""
from __future__ import annotations

import datetime as dt
import io
import re

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
NUM = r"(?:rs\.?|inr|₹)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
# Strongest label first: the first label that finds an amount decides.
TOTAL_LABELS = [r"grand\s*total", r"(?:net|total)\s*(?:amount\s*)?payable", r"amount\s*payable", r"invoice\s*(?:total|value|amount)", r"bill\s*(?:total|amount)",
                r"net\s*(?:amount|total)", r"total\s*amount", r"total\s*(?:rs\.?|inr|₹)", r"total"]


class BillReadError(Exception):
    """The bill could not be read; the message is safe to show the user."""


def pdf_text(blob: bytes) -> str:
    from pypdf import PdfReader
    try:
        r = PdfReader(io.BytesIO(blob))
        return "\n".join((p.extract_text() or "") for p in r.pages[:5])
    except Exception:
        raise BillReadError("This PDF could not be opened. Type the details in.")


def _amount(s: str) -> float:
    try:
        return round(float(s.replace(",", "")), 2)
    except ValueError:
        return 0.0


def _total(lines: list[str]) -> float:
    for label in TOTAL_LABELS:
        found = []
        for i, ln in enumerate(lines):
            if re.search(label, ln, re.I) and not re.search(r"sub\s*-?\s*total|total\s*(?:qty|quantity|items|tax|gst|discount)|in\s*words", ln, re.I):
                nums = [_amount(m) for m in re.findall(NUM, ln, re.I)]
                if not nums and i + 1 < len(lines):  # the figure sits on the next line
                    nums = [_amount(m) for m in re.findall(NUM, lines[i + 1], re.I)]
                nums = [n for n in nums if n > 0]
                if nums:
                    found.append(nums[-1])
        if found:
            return max(found)
    return 0.0


def _dates(text: str) -> list[dt.date]:
    today, cands = dt.date.today(), []
    yr = lambda y: (2000 + int(y) if 2000 + int(y) <= today.year else 1900 + int(y)) if len(y) <= 2 else int(y)
    for d, m, y in re.findall(r"\b(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{2,4})\b", text):
        cands.append((yr(y), int(m), int(d)))
    for d, m, y in re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-/,]+([A-Za-z]{3})[a-z]*[\s\-/,.]+(\d{2,4})\b", text):
        if m.lower() in MONTHS:
            cands.append((yr(y), MONTHS[m.lower()], int(d)))
    for y, m, d in re.findall(r"\b(20\d{2})-(\d{2})-(\d{2})\b", text):
        cands.append((int(y), int(m), int(d)))
    good = []
    for y, m, d in cands:
        try:
            day = dt.date(y, m, d)
        except ValueError:
            continue
        if dt.date(2000, 1, 1) <= day <= today:
            good.append(day)
    return good


def _date(text: str) -> str:
    """The date after a 'date' label if there is one, otherwise the first date on the bill."""
    for m in re.finditer(r"date\s*[:\-]?\s*(.{0,30})", text, re.I):
        found = _dates(m.group(1))
        if found:
            return found[0].isoformat()
    found = _dates(text)
    return found[0].isoformat() if found else ""


def _bill_no(text: str) -> str:
    for m in re.finditer(r"(?:tax\s*)?(?:invoice|inv|bill|cash\s*memo|receipt)\s*(?:no|number|#)\.?\s*[:\-#]?\s*([A-Za-z0-9][A-Za-z0-9/\-]{1,29})", text, re.I):
        if re.search(r"\d", m.group(1)):
            return m.group(1)
    for m in re.finditer(r"(?:^|\s)no\.?\s*[:\-]?\s*(\d{2,12})\b", text, re.I | re.M):
        return m.group(1)
    return ""


def _vendor(lines: list[str]) -> str:
    for ln in lines[:8]:
        t = ln.strip(" :-*|")
        if len(t) >= 3 and re.search(r"[A-Za-z]{3}", t) and not re.search(r"invoice|bill|gst|cash\s*memo|original|duplicate|tax|phone|mob|www|@|\d{6,}", t, re.I):
            return t[:200]
    return ""


def _fix_digits(text: str) -> str:
    """The reader often takes a 0 for the letter O (and a 1 for l or I) inside a figure: 1,8O0 is 1,800."""
    text = re.sub(r"(?<=[0-9,.])[Oo](?![A-Za-z])", "0", text)
    text = re.sub(r"(?<![A-Za-z])[Oo](?=[0-9,.]\d)", "0", text)
    return re.sub(r"(?<=\d)[lI](?=\d)", "1", text)


def parse_text(text: str) -> dict:
    """What a bill's printed text says: shop, bill number, date and the total payable."""
    text = _fix_digits(text or "")
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    out = {"vendor_name": _vendor(lines), "bill_no": _bill_no(text or ""), "bill_date": _date(text or ""), "total": _total(lines), "items": []}
    if not out["total"] and not out["bill_no"] and not out["bill_date"]:
        raise BillReadError("No bill details could be found. Type them in.")
    return out


def read_bill(blob: bytes | None, mime: str, text: str | None = None) -> dict:
    """From the text a photo was read into (`text`), or from the PDF's own text."""
    mime = (mime or "").lower()
    if text is None:
        if mime != "application/pdf":
            raise BillReadError("This photo needs to be read in the browser")
        text = pdf_text(blob or b"")
        if len(text.strip()) < 20:
            raise BillReadError("This PDF is a scan with no text in it. Type the details in.")
    return parse_text(text)
