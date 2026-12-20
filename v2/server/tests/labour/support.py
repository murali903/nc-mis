"""A fresh database with the application's own tables, the labour tables, and a small company:
one office, two projects and the people the tests act as."""
import tempfile
import unittest
from pathlib import Path

from app import core, db
from app.labour import schema

PEOPLE = [  # id, name, MIS role, reports to
    ("md", "Murali", "md", None),
    ("admin", "Admin", "admin", "md"),
    ("ops", "Lokesh", "general_manager", "md"),
    ("pm", "Project Manager", "project_manager", "ops"),
    ("qs", "QS", "site_engineer", "pm"),
    ("se1", "Shiva", "site_engineer", "pm"),
    ("se2", "Shankar", "site_engineer", "pm"),
    ("acc", "Accounts", "site_engineer", "md"),
    ("out", "Outsider", "site_engineer", "pm"),
]


class LabourCase(unittest.TestCase):
    """Base for tests that call the module's use-cases directly, each as a named person."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old_path = db.DB_PATH
        db.DB_PATH = Path(self.tmp.name) / "t.db"
        schema.forget()
        self.conn = db.connect()
        db.init(self.conn)
        c = self.conn
        c.execute("INSERT INTO companies(id, code, name) VALUES ('c1', 'NC', 'Navya Constructions')")
        c.execute("INSERT INTO offices(id, company_id, code, name) VALUES ('o1', 'c1', 'HYD', 'Hyderabad')")
        for sid, code in (("cif", "CIF"), ("zpb", "ZPB")):
            c.execute("INSERT INTO sites(id, company_id, office_id, code, name, location) VALUES (?, 'c1', 'o1', ?, ?, 'Hyderabad')", (sid, code, code + " project"))
        c.execute("INSERT INTO roles(id, company_id, key, name, permissions) VALUES ('r1', 'c1', 'admin', 'Administrator', '[\"admin.manage\"]')")
        for key in ("md", "general_manager", "project_manager", "site_engineer"):
            c.execute("INSERT INTO roles(id, company_id, key, name, permissions) VALUES (?, 'c1', ?, ?, '[]')", ("r_" + key, key, key))
        for mid, name, role, boss in PEOPLE:
            c.execute("INSERT INTO members(id, company_id, name, email, password_hash, role_key, reports_to) VALUES (?, 'c1', ?, ?, 'x', ?, ?)",
                      (mid, name, mid + "@x.com", role, boss))
        schema.apply(c)

    def tearDown(self):
        self.conn.close()
        db.DB_PATH = self._old_path
        schema.forget()
        self.tmp.cleanup()

    def as_(self, member_id: str) -> core.Ctx:
        return core.make_ctx(self.conn, member_id)
