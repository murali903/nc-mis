"""No money value is ever sent to someone who is only a Site Engineer."""
import unittest

from app.labour import access
from app.labour.rules import scope
from app.labour.rules.scope import Access

WORK_ORDER = {
    "number": "CIF/WO/014", "vendor": {"name": "Mandal", "tds_rate": 1, "gst_rate": 18, "bank_account_no": "123", "bank_ifsc": "HDFC0001"},
    "value": 250000, "weekly_advance_per_person": 1500, "sd_pct": 5, "expected_strength": 12,
    "items": [{"sub_head": "Column shuttering", "unit": "sq m", "quantity": 500, "rate": 310, "amount": 155000},
              {"labour_category": "Carpenter", "quantity": 100, "rate": 950, "amount": 95000}],
    "history": [{"action": "Approved", "detail": {"total": 250000}}],
}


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


class MoneyFilter(unittest.TestCase):
    def test_site_engineer_gets_no_money_or_bank_key_at_any_depth(self):
        engineer = Access("x", project_roles={"cif": scope.SITE_ENGINEER})
        sent = access.shaped(engineer, WORK_ORDER, "cif")
        self.assertEqual(keys(sent) & (access.MONEY_KEYS | access.BANK_KEYS), set())
        self.assertEqual(sent["items"][0], {"sub_head": "Column shuttering", "unit": "sq m", "quantity": 500})
        self.assertEqual(sent["expected_strength"], 12)

    def test_the_original_is_not_changed(self):
        access.shaped(Access("x", project_roles={"cif": scope.SITE_ENGINEER}), WORK_ORDER, "cif")
        self.assertEqual(WORK_ORDER["items"][0]["rate"], 310)

    def test_pm_sees_money_but_not_bank_details(self):
        sent = access.shaped(Access("x", project_roles={"cif": scope.PM}), WORK_ORDER, "cif")
        self.assertEqual(sent["value"], 250000)
        self.assertEqual(keys(sent) & access.BANK_KEYS, set())

    def test_accounts_and_managing_partner_see_everything(self):
        for role in (scope.ACCOUNTS, scope.MANAGING_PARTNER):
            sent = access.shaped(Access("x", global_roles=frozenset({role})), WORK_ORDER, "cif")
            self.assertEqual(sent, WORK_ORDER, role)

    def test_engineer_on_one_project_pm_on_another(self):
        both = Access("x", project_roles={"cif": scope.SITE_ENGINEER, "zpb": scope.PM})
        self.assertNotIn("value", access.shaped(both, WORK_ORDER, "cif"))
        self.assertIn("value", access.shaped(both, WORK_ORDER, "zpb"))


if __name__ == "__main__":
    unittest.main()
