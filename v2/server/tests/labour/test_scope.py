"""Who may do what: the rules on their own, with no database."""
import unittest

from app.labour.rules import scope
from app.labour.rules.scope import Access


class Scope(unittest.TestCase):
    def test_someone_with_no_role_has_no_place(self):
        a = Access("x")
        self.assertFalse(a.any)
        self.assertFalse(a.sees_project("cif"))
        for action in scope.ALLOWED:
            self.assertFalse(a.can(action, "cif"), action)

    def test_project_role_counts_only_on_its_own_project(self):
        a = Access("x", project_roles={"cif": scope.PM})
        self.assertTrue(a.sees_project("cif"))
        self.assertFalse(a.sees_project("zpb"))
        self.assertTrue(a.can(scope.WO_SUBMIT, "cif"))
        self.assertFalse(a.can(scope.WO_SUBMIT, "zpb"))

    def test_one_person_different_roles_on_different_projects(self):
        a = Access("x", project_roles={"cif": scope.QS, "zpb": scope.SITE_ENGINEER})
        self.assertTrue(a.can(scope.WO_DRAFT, "cif"))
        self.assertFalse(a.can(scope.WO_DRAFT, "zpb"))
        self.assertTrue(a.can(scope.ENTRY_ENTER, "zpb"))
        self.assertTrue(a.sees_money("cif"))
        self.assertFalse(a.sees_money("zpb"))

    def test_head_office_roles_cover_every_project(self):
        for role in scope.GLOBAL_ROLES:
            a = Access("x", global_roles=frozenset({role}))
            self.assertTrue(a.sees_project("anything"), role)
            self.assertTrue(a.can(scope.PROJECT_VIEW, "anything"), role)

    def test_site_engineer_enters_and_picks_and_nothing_else(self):
        a = Access("x", project_roles={"cif": scope.SITE_ENGINEER})
        allowed = {action for action in scope.ALLOWED if a.can(action, "cif")}
        self.assertEqual(allowed, {scope.ENTRY_ENTER, scope.VENDOR_PICK, scope.WO_VIEW})

    def test_site_engineer_never_creates_or_edits_a_vendor(self):
        self.assertNotIn(scope.SITE_ENGINEER, scope.ALLOWED[scope.VENDOR_EDIT])
        self.assertNotIn(scope.SITE_ENGINEER, scope.ALLOWED[scope.VENDOR_EDIT_ACCOUNTS])

    def test_qs_drafts_but_only_the_pm_submits(self):
        qs, pm = Access("q", project_roles={"cif": scope.QS}), Access("p", project_roles={"cif": scope.PM})
        self.assertTrue(qs.can(scope.WO_DRAFT, "cif"))
        self.assertFalse(qs.can(scope.WO_SUBMIT, "cif"))
        self.assertTrue(pm.can(scope.WO_SUBMIT, "cif"))

    def test_viewer_and_backup_approver_change_nothing(self):
        writes = {scope.SETUP, scope.MASTERS_EDIT, scope.VENDOR_EDIT, scope.VENDOR_EDIT_ACCOUNTS, scope.WO_DRAFT,
                  scope.WO_SUBMIT, scope.WO_ASSIGN, scope.ENTRY_ENTER, scope.ENTRY_ON_BEHALF}
        for role in (scope.VIEWER, scope.BACKUP_APPROVER):
            a = Access("x", global_roles=frozenset({role}))
            self.assertEqual({w for w in writes if a.can(w, "cif")}, set(), role)

    def test_only_accounts_touches_tax_and_bank_fields(self):
        self.assertEqual(scope.ALLOWED[scope.VENDOR_EDIT_ACCOUNTS], frozenset({scope.ACCOUNTS}))
        self.assertTrue(Access("x", global_roles=frozenset({scope.ACCOUNTS})).sees_bank_details())
        self.assertTrue(Access("x", global_roles=frozenset({scope.MANAGING_PARTNER})).sees_bank_details())
        self.assertFalse(Access("x", project_roles={"cif": scope.PM}).sees_bank_details())
        self.assertFalse(Access("x", global_roles=frozenset({scope.VIEWER})).sees_bank_details())

    def test_admin_sets_up_but_does_not_do_the_work(self):
        a = Access("x", is_admin=True)
        self.assertTrue(a.can(scope.SETUP))
        self.assertTrue(a.can(scope.PROJECT_VIEW, "cif"))
        for action in (scope.WO_DRAFT, scope.WO_SUBMIT, scope.ENTRY_ENTER, scope.MASTERS_EDIT):
            self.assertFalse(a.can(action, "cif"), action)

    def test_money_is_hidden_only_when_site_engineer_is_all_they_are(self):
        self.assertFalse(Access("x", project_roles={"cif": scope.SITE_ENGINEER}).sees_money("cif"))
        self.assertTrue(Access("x", project_roles={"cif": scope.SITE_ENGINEER}, global_roles=frozenset({scope.VIEWER})).sees_money("cif"))
        self.assertTrue(Access("x", project_roles={"cif": scope.PM}).sees_money("cif"))


if __name__ == "__main__":
    unittest.main()
