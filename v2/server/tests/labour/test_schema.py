"""The migration scripts: they add what the design says, are safe to run twice, roll back cleanly,
and leave the existing application's data and tables exactly as they were."""
import tempfile
import unittest
from pathlib import Path

from app import db
from app.labour import schema

LABOUR_TABLES = {"lb_schema_migrations", "lb_project_members", "lb_global_roles", "lb_member_limits",
                 "lb_work_head_names", "lb_work_heads", "lb_sub_heads", "lb_labour_categories", "lb_vendors",
                 "lb_work_orders", "lb_wo_revisions", "lb_wo_items", "lb_wo_engineers",
                 "lb_attendance_days", "lb_attendance_entries", "lb_attendance_lines", "lb_attendance_revisions", "lb_engineer_absences"}
SITE_COLUMNS = {"client", "start_date", "tally_cost_centre", "project_status"}


def tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}


def columns(conn, table: str) -> set[str]:
    return {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}


@unittest.skipIf(db.USE_PG, "structure checks read SQLite's catalogue; the API tests cover Postgres")
class Migrations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name) / "t.db")
        db.init(self.conn)
        # one existing company, office and site, as the application would have them
        self.conn.execute("INSERT INTO companies(id, code, name) VALUES ('c1', 'NC', 'Navya Constructions')")
        self.conn.execute("INSERT INTO offices(id, company_id, code, name) VALUES ('o1', 'c1', 'HYD', 'Hyderabad')")
        self.conn.execute("INSERT INTO sites(id, company_id, office_id, code, name, budget) VALUES ('s1', 'c1', 'o1', 'CIF', 'CIF project', 1000)")
        self.before_tables = tables(self.conn)
        self.before_site_columns = columns(self.conn, "sites")
        self.before_site = dict(db.row(self.conn, "SELECT * FROM sites WHERE id='s1'"))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_not_installed_until_applied(self):
        self.assertFalse(schema.installed(self.conn))
        self.assertEqual(schema.applied_versions(self.conn), [])
        schema.apply(self.conn)
        self.assertTrue(schema.installed(self.conn))
        self.assertEqual(schema.applied_versions(self.conn), list(range(1, len(schema.migration_files()) + 1)))

    def test_adds_only_labour_tables_and_the_site_columns(self):
        schema.apply(self.conn)
        added = tables(self.conn) - self.before_tables
        self.assertTrue(LABOUR_TABLES <= added)
        self.assertTrue(all(t.startswith("lb_") for t in added), added)
        self.assertEqual(columns(self.conn, "sites") - self.before_site_columns, SITE_COLUMNS)

    def test_existing_site_row_is_unchanged_and_new_columns_are_empty(self):
        schema.apply(self.conn)
        after = dict(db.row(self.conn, "SELECT * FROM sites WHERE id='s1'"))
        for k, v in self.before_site.items():
            self.assertEqual(after[k], v, k)
        for c in SITE_COLUMNS:
            self.assertIsNone(after[c], c)

    def test_safe_to_run_twice(self):
        schema.apply(self.conn)
        self.conn.execute("INSERT INTO members(id, company_id, name, email, password_hash, role_key) VALUES ('m1', 'c1', 'A', 'a@x.com', 'x', 'admin')")
        self.conn.execute("INSERT INTO lb_project_members(id, company_id, site_id, member_id, role, created_by, created_at, updated_at) VALUES ('p1', 'c1', 's1', 'm1', 'pm', 'm1', 't', 't')")
        schema.apply(self.conn)
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_project_members")["n"], 1)
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_schema_migrations WHERE version=1")["n"], 1)

    def test_one_labour_role_per_user_per_project_and_only_known_roles(self):
        schema.apply(self.conn)
        self.conn.execute("INSERT INTO members(id, company_id, name, email, password_hash, role_key) VALUES ('m1', 'c1', 'A', 'a@x.com', 'x', 'admin')")
        ins = "INSERT INTO lb_project_members(id, company_id, site_id, member_id, role, created_by, created_at, updated_at) VALUES (?, 'c1', 's1', 'm1', ?, 'm1', 't', 't')"
        self.conn.execute(ins, ("p1", "qs"))
        with self.assertRaises(db.IntegrityError):
            self.conn.execute(ins, ("p2", "pm"))                 # second role on the same project
        with self.assertRaises(db.IntegrityError):
            self.conn.execute("INSERT INTO lb_global_roles(id, company_id, member_id, role, created_by, created_at) VALUES ('g1', 'c1', 'm1', 'owner', 'm1', 't')")
        with self.assertRaises(db.IntegrityError):
            self.conn.execute("UPDATE sites SET project_status='paused' WHERE id='s1'")
        self.conn.execute("UPDATE sites SET project_status='on_hold' WHERE id='s1'")

    def test_rollback_restores_the_database_exactly(self):
        schema.apply(self.conn)
        schema.rollback(self.conn)
        self.assertEqual(tables(self.conn), self.before_tables)
        self.assertEqual(columns(self.conn, "sites"), self.before_site_columns)
        self.assertEqual(dict(db.row(self.conn, "SELECT * FROM sites WHERE id='s1'")), self.before_site)
        self.assertFalse(schema.installed(self.conn))
        schema.rollback(self.conn)                               # rolling back twice is harmless
        schema.apply(self.conn)                                  # and it can be applied again
        self.assertTrue(schema.installed(self.conn))

    def test_starting_labour_categories_are_loaded_once(self):
        schema.apply(self.conn)
        names = [r["name"] for r in db.rows(self.conn, "SELECT name FROM lb_labour_categories WHERE company_id='c1' ORDER BY sort_order")]
        self.assertEqual(names, ["Carpenter", "Bar bender", "Mason", "Tile mason", "Painter", "Plumber", "Electrician", "Male helper", "Female helper"])
        self.conn.execute("UPDATE lb_labour_categories SET name='Shuttering carpenter' WHERE name='Carpenter'")
        schema.apply(self.conn)                                  # a renamed one is not added back as a duplicate id
        self.assertEqual(db.row(self.conn, "SELECT COUNT(*) n FROM lb_labour_categories WHERE company_id='c1'")["n"], 9)

    def test_rollback_removes_the_modules_settings_and_leaves_the_rest(self):
        schema.apply(self.conn)
        self.conn.execute("INSERT INTO settings(company_id, key, value) VALUES ('c1', 'labour.backdate_days', '3')")
        self.conn.execute("INSERT INTO settings(company_id, key, value) VALUES ('c1', 'default_gst', '18')")
        schema.rollback(self.conn)
        self.assertEqual([r["key"] for r in db.rows(self.conn, "SELECT key FROM settings")], ["default_gst"])

    def test_every_migration_has_a_rollback(self):
        forward = [f.name[:-4] for f in schema.migration_files()]
        back = [f.name[:-len(".rollback.sql")] for f in schema.rollback_files()]
        self.assertEqual(sorted(forward), sorted(back))
        self.assertTrue(forward)


if __name__ == "__main__":
    unittest.main()
