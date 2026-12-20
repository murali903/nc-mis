"""Reading a small table out of an uploaded Excel (.xlsx) or CSV file.

The first row holds the headings. Heading names are matched without regard to capitals, spaces
around them or a trailing unit in brackets, so "BOQ Quantity" and " boq quantity (sq m) " both
count as "boq quantity".
"""
from __future__ import annotations

import csv
import io
import re

from ..domain.model import RuleError

MAX_BYTES = 4 * 1024 * 1024


def _heading(v) -> str:
    s = re.sub(r"\(.*?\)", "", str(v or "")).strip().lower()
    return re.sub(r"\s+", " ", s)


def _cell(v):
    if v is None:
        return None
    if isinstance(v, str):
        v = v.strip()
        return v or None
    if isinstance(v, float) and v == int(v):
        return int(v)
    return v


def _grid(filename: str, blob: bytes) -> list[list]:
    name = str(filename or "").lower()
    if not isinstance(blob, (bytes, bytearray)) or not blob:
        raise RuleError("The file is empty")
    if len(blob) > MAX_BYTES:
        raise RuleError("The file is larger than 4 MB")
    if name.endswith(".csv"):
        try:
            text = bytes(blob).decode("utf-8-sig")
        except UnicodeDecodeError:
            text = bytes(blob).decode("latin-1")
        return [row for row in csv.reader(io.StringIO(text))]
    if name.endswith(".xlsx"):
        try:
            import openpyxl
            book = openpyxl.load_workbook(io.BytesIO(bytes(blob)), read_only=True, data_only=True)
            sheet = book.worksheets[0]
            return [list(row) for row in sheet.iter_rows(values_only=True)]
        except RuleError:
            raise
        except Exception:
            raise RuleError("The Excel file could not be read. Save it as .xlsx (not .xls) and try again.")
    raise RuleError("Upload an Excel file (.xlsx) or a CSV file")


def read_table(filename: str, blob: bytes, required: tuple, optional: tuple = (), max_rows: int = 500) -> list[tuple[int, dict]]:
    """The data rows as (row number in the sheet, {heading: value}). Blank rows are skipped."""
    grid = _grid(filename, blob)
    head_at = next((i for i, row in enumerate(grid) if any(_cell(c) is not None for c in row)), None)
    if head_at is None:
        raise RuleError("The sheet is empty")
    headings = [_heading(c) for c in grid[head_at]]
    missing = [h for h in required if h not in headings]
    if missing:
        raise RuleError("The sheet needs these headings in its first row: %s. Missing: %s." % (", ".join(required + optional), ", ".join(missing)))
    wanted = {h: headings.index(h) for h in required + optional if h in headings}
    out = []
    for i, row in enumerate(grid[head_at + 1:], start=head_at + 2):
        values = {h: _cell(row[at]) if at < len(row) else None for h, at in wanted.items()}
        if all(v is None for v in values.values()):
            continue
        out.append((i, values))
        if len(out) > max_rows:
            raise RuleError("The sheet has more than %d rows. Split it and upload in parts." % max_rows)
    return out
