"""The money filter removes fields by name, so a new money column with a new name would reach a Site Engineer.
This test reads every column the migrations create and fails when a column that looks like money is not on the list."""
import re
import unittest

from app.labour import access, schema

LOOKS_LIKE_MONEY = re.compile(r"rate|amount|value|total|price|cost|advance|limit|_pct|tds|gst|payable|paid|budget|retention|deduct|bill", re.I)
# Columns whose names match the pattern but are not rupee values (say why next to each one).
NOT_MONEY = {
    "gst_registered",        # a yes/no flag about the vendor
    "gstin",                 # the vendor's tax registration number, not an amount
    "wo_unlimited",          # on the list already; kept here only to show the pattern
    "validity_months",       # months, not rupees
    "bill_id", "locked_by_bill_id",     # a link to a bill, no amount
    "advance_id",            # a link from a payment row to its advance, no amount
    "weekly_billing",        # a yes/no flag on the work order: billed every week from the daily labour reports
}


def columns() -> set:
    found = set()
    for f in schema.migration_files():
        for m in re.finditer(r"^\s+([a-z_]+)\s+(?:TEXT|INTEGER|NUMERIC|REAL|BIGINT)", f.read_text(encoding="utf8"), re.M | re.I):
            found.add(m.group(1))
    return found


class MoneyNames(unittest.TestCase):
    def test_every_money_looking_column_is_filtered_or_explained(self):
        listed = access.MONEY_KEYS | access.BANK_KEYS
        loose = sorted(c for c in columns() if LOOKS_LIKE_MONEY.search(c) and c not in listed and c not in NOT_MONEY)
        self.assertEqual(loose, [], "These columns look like money but a Site Engineer would be sent them. Add them to MONEY_KEYS in "
                                    "labour/access.py, or to NOT_MONEY here with the reason: %s" % loose)

    def test_the_filter_removes_the_listed_names_at_any_depth(self):
        out = access.without_money({"a": 1, "b": [{"rate": 5, "c": {"total": 9, "keep": 2}}], "bank_ifsc": "X"})
        self.assertEqual(out, {"a": 1, "b": [{"c": {"keep": 2}}]})
