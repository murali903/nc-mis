"""Setting up a project's labour team, head-office roles and limits, and what each person can then see."""
from decimal import Decimal

from app import db
from app.core import Forbidden, NotFound
from app.domain.model import RuleError
from app.labour import access, schema, team
from app.labour.rules import scope

from .support import LabourCase


class Team(LabourCase):
    def setUp(self):
        super().setUp()
        admin = self.as_("admin")
        for member, role in (("pm", "pm"), ("qs", "qs"), ("se1", "site_engineer")):
            team.set_team_member(admin, "cif", {"member_id": member, "role": role})
        team.set_global_role(admin, {"member_id": "md", "role": "managing_partner", "on": True})
        team.set_global_role(admin, {"member_id": "acc", "role": "accounts", "on": True})

    # -- who can set things up
    def test_only_admin_sets_up(self):
        for who in ("md", "pm", "qs", "se1", "acc", "out"):
            ctx = self.as_(who)
            with self.assertRaises((Forbidden, NotFound), msg=who):
                team.set_team_member(ctx, "cif", {"member_id": "se2", "role": "site_engineer"})
            with self.assertRaises(Forbidden, msg=who):
                team.set_global_role(ctx, {"member_id": who, "role": "managing_partner", "on": True})
            with self.assertRaises(Forbidden, msg=who):
                team.set_limit(ctx, {"member_id": who, "wo_unlimited": True})
            with self.assertRaises((Forbidden, NotFound), msg=who):
                team.update_project(ctx, "cif", {"client": "x"})
            with self.assertRaises(Forbidden, msg=who):
                team.people(ctx)

    # -- team
    def test_team_is_listed_with_roles_and_bosses(self):
        t = team.get_project(self.as_("admin"), "cif")["team"]
        self.assertEqual([(m["member_id"], m["role"]) for m in t], [("pm", "pm"), ("qs", "qs"), ("se1", "site_engineer")])
        self.assertEqual(t[2]["reports_to_name"], "Project Manager")

    def test_role_can_be_changed_and_removed_and_given_back(self):
        admin = self.as_("admin")
        team.set_team_member(admin, "cif", {"member_id": "qs", "role": "pm"})
        self.assertEqual(access.for_member(admin, "qs").project_roles, {"cif": "pm"})
        team.set_team_member(admin, "cif", {"member_id": "qs", "role": None})
        self.assertEqual(access.for_member(admin, "qs").project_roles, {})
        team.set_team_member(admin, "cif", {"member_id": "qs", "role": "qs"})
        self.assertEqual(access.for_member(admin, "qs").project_roles, {"cif": "qs"})
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_project_members WHERE member_id='qs'")["n"], 1)

    def test_same_person_different_roles_on_two_projects(self):
        admin = self.as_("admin")
        team.set_team_member(admin, "zpb", {"member_id": "se1", "role": "qs"})
        self.assertEqual(access.for_member(admin, "se1").project_roles, {"cif": "site_engineer", "zpb": "qs"})

    def test_bad_input_is_refused(self):
        admin = self.as_("admin")
        with self.assertRaises(RuleError):
            team.set_team_member(admin, "cif", {"member_id": "se2", "role": "boss"})
        with self.assertRaises(RuleError):
            team.set_team_member(admin, "cif", {"member_id": "nobody", "role": "pm"})
        with self.assertRaises(NotFound):
            team.set_team_member(admin, "nowhere", {"member_id": "se2", "role": "pm"})
        with self.assertRaises(RuleError):
            team.set_global_role(admin, {"member_id": "md", "role": "pm", "on": True})
        self.conn.execute("UPDATE members SET active=0 WHERE id='se2'")
        with self.assertRaises(RuleError):
            team.set_team_member(self.as_("admin"), "cif", {"member_id": "se2", "role": "site_engineer"})

    def test_deactivated_person_loses_their_standing(self):
        self.conn.execute("UPDATE members SET active=0 WHERE id='se1'")
        admin = self.as_("admin")
        self.assertFalse(access.for_member(admin, "se1").any)
        self.assertNotIn("se1", [m["member_id"] for m in team.get_project(admin, "cif")["team"]])

    # -- visibility
    def test_site_staff_see_only_their_projects(self):
        self.assertEqual([p["code"] for p in team.list_projects(self.as_("pm"))], ["CIF"])
        with self.assertRaises(NotFound):
            team.get_project(self.as_("pm"), "zpb")

    def test_head_office_sees_every_project(self):
        for who in ("md", "acc", "admin"):
            self.assertEqual([p["code"] for p in team.list_projects(self.as_(who))], ["CIF", "ZPB"], who)

    def test_site_engineer_and_outsider_do_not_see_project_setup(self):
        with self.assertRaises(Forbidden):
            team.list_projects(self.as_("se1"))
        with self.assertRaises(Forbidden):
            team.list_projects(self.as_("out"))
        with self.assertRaises(Forbidden):
            team.get_project(self.as_("out"), "cif")

    def test_status_says_what_the_person_is(self):
        s = team.status(self.as_("se1"))
        self.assertEqual((s["installed"], s["member"], s["admin"]), (True, True, False))
        self.assertEqual([(p["code"], p["role"]) for p in s["projects"]], [("CIF", "site_engineer")])
        self.assertFalse(team.status(self.as_("out"))["member"])
        self.assertEqual(team.status(self.as_("md"))["global_roles"], ["managing_partner"])

    # -- project fields
    def test_project_fields_are_saved_and_nothing_else_on_the_site_changes(self):
        before = db.row(self.conn, "SELECT id, company_id, office_id, code, name, location, budget, active FROM sites WHERE id='cif'")
        p = team.update_project(self.as_("admin"), "cif", {"client": " Client A ", "start_date": "2026-11-01", "tally_cost_centre": "CIF-HYD", "status": "on_hold"})
        self.assertEqual((p["client"], p["start_date"], p["tally_cost_centre"], p["status"]), ("Client A", "2026-11-01", "CIF-HYD", "on_hold"))
        after = db.row(self.conn, "SELECT id, company_id, office_id, code, name, location, budget, active FROM sites WHERE id='cif'")
        self.assertEqual(before, after)

    def test_project_status_follows_the_site_until_set(self):
        self.assertEqual(team.get_project(self.as_("admin"), "cif")["status"], "active")
        self.conn.execute("UPDATE sites SET active=0 WHERE id='zpb'")
        self.assertEqual(team.get_project(self.as_("admin"), "zpb")["status"], "closed")
        with self.assertRaises(RuleError):
            team.update_project(self.as_("admin"), "cif", {"status": "paused"})
        with self.assertRaises(RuleError):
            team.update_project(self.as_("admin"), "cif", {"start_date": "31-12-2026"})

    # -- limits
    def test_nobody_has_work_order_authority_until_given_it(self):
        admin = self.as_("admin")
        self.assertIsNone(team.wo_limit_of(admin, "pm"))
        team.set_limit(admin, {"member_id": "pm", "wo_limit": "200000"})
        self.assertEqual(team.wo_limit_of(admin, "pm"), Decimal("200000"))
        team.set_limit(admin, {"member_id": "md", "wo_unlimited": True})
        self.assertEqual(team.wo_limit_of(admin, "md"), Decimal("Infinity"))
        team.set_limit(admin, {"member_id": "pm", "wo_limit": ""})
        self.assertIsNone(team.wo_limit_of(admin, "pm"))

    def test_bad_limits_are_refused(self):
        admin = self.as_("admin")
        for bad in ("-5", "abc", "1e400", "NaN", [], True, "9999999999999999"):
            with self.assertRaises(RuleError, msg=bad):
                team.set_limit(admin, {"member_id": "pm", "wo_limit": bad})

    def test_junk_input_is_refused_never_crashes(self):
        admin = self.as_("admin")
        junk = [None, "", "abc", -1, 0, 1e300, -1e300, "1e400", "NaN", [], {}, [1, "x"], {"a": 1}, "9" * 400, True, "2026-13-45", "'; DROP TABLE x;--"]
        calls = [
            lambda j: team.set_team_member(admin, "cif", {"member_id": j, "role": j}),
            lambda j: team.set_team_member(admin, "cif", {"member_id": "se2", "role": j}),
            lambda j: team.set_global_role(admin, {"member_id": j, "role": j, "on": j}),
            lambda j: team.set_global_role(admin, {"member_id": "md", "role": j, "on": j}),
            lambda j: team.set_limit(admin, {"member_id": j, "wo_limit": j, "wo_unlimited": j}),
            lambda j: team.set_limit(admin, {"member_id": "pm", "wo_limit": j}),
            lambda j: team.update_project(admin, "cif", {"client": j, "start_date": j, "tally_cost_centre": j, "status": j}),
            lambda j: team.update_project(admin, "cif", {"start_date": j}),
            lambda j: team.update_project(admin, "cif", {"client": j}),
            lambda j: team.get_project(admin, j if isinstance(j, str) else "x"),
        ]
        for call in calls:
            for j in junk:
                try:
                    call(j)
                except RuleError:
                    pass                        # a refusal with a message is the right answer

    # -- audit
    def test_every_change_is_logged_with_old_and_new(self):
        admin = self.as_("admin")
        team.set_team_member(admin, "cif", {"member_id": "qs", "role": "pm"})
        team.set_limit(admin, {"member_id": "pm", "wo_limit": 50000})
        types = [e["type"] for e in db.rows(self.conn, "SELECT type FROM events WHERE type LIKE 'labour.%' ORDER BY id")]
        self.assertEqual(types.count("labour.team.changed"), 4)
        self.assertEqual(types.count("labour.global_role.changed"), 2)
        self.assertEqual(types.count("labour.limit.changed"), 1)
        last = db.row(self.conn, "SELECT payload FROM events WHERE type='labour.team.changed' ORDER BY id DESC LIMIT 1")["payload"]
        self.assertIn('"old": "qs"', last)
        self.assertIn('"new": "pm"', last)

    def test_saving_the_same_thing_twice_logs_once(self):
        admin = self.as_("admin")
        n = lambda: db.row(self.conn, "SELECT COUNT(*) n FROM events WHERE type LIKE 'labour.%'")["n"]
        before = n()
        team.set_team_member(admin, "cif", {"member_id": "pm", "role": "pm"})
        team.set_global_role(admin, {"member_id": "md", "role": "managing_partner", "on": True})
        self.assertEqual(n(), before)

    # -- not installed
    def test_module_is_switched_off_until_its_tables_exist(self):
        schema.rollback(self.conn)
        self.assertEqual(team.status(self.as_("admin")), {"installed": False, "pending_migrations": schema.expected_versions()})
        with self.assertRaises(access.NotInstalled):
            team.list_projects(self.as_("admin"))

    def test_every_endpoint_but_status_checks_the_tables_first(self):
        import re
        from pathlib import Path
        from app.labour import masters, vendors, work_orders
        schema.rollback(self.conn)
        admin = self.as_("admin")
        # use-cases that look a record up before anything else would hit a missing table without the guard
        for fn in (lambda c: masters.work_head(c, "x"), lambda c: masters.update_sub_head(c, "x", {}), lambda c: work_orders.submit(c, "x"),
                   lambda c: work_orders.approve(c, "x"), lambda c: work_orders.cancel(c, "x", "r"), lambda c: vendors.get_vendor(c, "x")):
            with self.assertRaises(access.NotInstalled):
                access.installed_only(fn)(admin)
        router = (Path(access.__file__).parent / "router.py").read_text(encoding="utf8")
        self.assertEqual(len(re.findall(r"app_read\(request, team\.status\)", router)), 1)
        self.assertEqual(len(re.findall(r"\bapp_(read|write)\(", router)), 3)          # status, and the two guarded wrappers

    def test_module_stays_off_while_a_migration_is_missing(self):
        self.conn.execute("DELETE FROM lb_schema_migrations WHERE version=2")       # as if only 0001 had been run
        schema.forget()
        self.assertEqual(team.status(self.as_("admin")), {"installed": False, "pending_migrations": [2]})
        with self.assertRaises(access.NotInstalled):
            team.list_projects(self.as_("admin"))


if __name__ == "__main__":
    import unittest
    unittest.main()
