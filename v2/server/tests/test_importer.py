"""The data import, with made-up records only."""
import tempfile
from pathlib import Path

import openpyxl

from app import db, importer, seed

PEOPLE = {"site": {"code": "ZZS", "name": "ZZ Site", "location": "ZZ", "office": "VSKP"},
          "roles": [{"key": "local_purchases", "name": "Local Purchases", "permissions": ["receipt.record"]}],
          "people": [{"name": "ZZ Manager", "email": "zz.pm@example.com", "phone": "9000000001", "role": "project_manager", "site": True},
                     {"name": "ZZ Buyer", "email": "zz.buy@example.com", "role": "procurement_manager", "po_limit": 15000},
                     {"name": "ZZ Local", "email": "zz.local@example.com", "role": "local_purchases", "reports_to": "zz.pm@example.com", "site": True},
                     {"name": "ZZ No Mail", "email": "", "role": "storekeeper"}]}


def _sheet(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["ZZ list"])
    ws.append(["S.No", "Vendor / Company Name", "Material / Service Supplied", "GSTIN", "Address", "Phone", "Email / Website", "Bank Details"])
    ws.append([1, "ZZ Traders", "wire", "", "ZZ Road", "9000000002 (A) / 0891-2526009", "zz@example.com", "SECRET-BANK"])
    ws.append([2, "ZZ Bad GST", "sand", "37ABCDE1234F1Z0", "", "", "www.example.com", ""])
    wb.save(path)


def test_trial_run_saves_nothing_then_apply_adds_once(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setattr(db, "DB_PATH", Path(tmp) / "i.db")
        monkeypatch.setattr(db, "USE_PG", False)
        monkeypatch.setattr(db, "UPLOAD_DIR", Path(tmp) / "up")
        conn = db.connect()
        db.init(conn)
        with db.tx(conn):
            seed.structure(conn, "Local-test-9a")
        _sheet(Path(tmp) / "v.xlsx")
        vendors = importer.read_vendors(str(Path(tmp) / "v.xlsx"))
        count = lambda t: conn.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
        before = (count("vendors"), count("members"), count("sites"))
        trial = importer.run(conn, vendors, PEOPLE, "Temp-pass-1", apply=False)
        assert (trial["vendors"], trial["people"]) == (2, 3)
        assert (count("vendors"), count("members"), count("sites")) == before
        real = importer.run(conn, vendors, PEOPLE, "Temp-pass-1", apply=True)
        assert (real["vendors"], real["people"]) == (2, 3)
        assert any("no email" in s for s in real["skipped"]) and any("check digit" in s for s in real["notes"])
        v = db.row(conn, "SELECT * FROM vendors WHERE name='ZZ Traders'")
        assert v["phone"] == "9000000002" and "0891-2526009" in v["contact"] and "SECRET" not in str(dict(v))
        m = db.row(conn, "SELECT * FROM members WHERE email='zz.buy@example.com'")
        assert m["po_limit"] == 15000 and m["must_change_password"] == 1
        again = importer.run(conn, vendors, PEOPLE, "Temp-pass-1", apply=True)
        assert (again["vendors"], again["people"]) == (0, 0)
        conn.close()
