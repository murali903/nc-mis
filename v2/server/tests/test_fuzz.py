"""Every endpoint, every role, with empty, wrong-typed and junk input: the server must answer with a
refusal (4xx) and never an internal error (5xx)."""
import datetime as dt
import io
import itertools
import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import db, seed

PASSWORD = os.environ.get("MIS_SEED_PASSWORD", "Local-test-9a")
ROLES = ("site1", "store1", "pm", "proc", "clerk1", "md", "admin")
soon = (dt.date.today() + dt.timedelta(days=7)).isoformat()

JUNK = [None, "", "abc", -1, 0, 1e300, -1e300, "1e400", "NaN", [], {}, [1, "x"], {"a": 1}, "9" * 400, True, "2026-13-45", "'; DROP TABLE x;--"]
FIELDS = ["site_id", "required_date", "priority", "purpose", "items", "submit", "allow_duplicate", "version", "indent_id", "vendor_id", "office_id",
          "delivery_date", "remarks", "terms", "quotation_declaration", "no_indent_reason", "po_id", "lines", "challan_no", "photo_ids",
          "buyer_id", "source", "expected_date", "name", "email", "password", "role_key", "reports_to", "po_limit", "po_unlimited", "site_ids",
          "active", "code", "budget", "gstin", "phone", "address", "pincode", "state", "permissions", "default_po_limit", "unlimited", "key",
          "identifier", "current", "new", "username", "body", "path", "bill_no", "bill_date", "vendor_name", "reason", "confirm", "default_gst"]
ITEMS = [[{"description": "x", "unit": "kg", "quantity": q, "rate": q, "gst_pct": q, "indent_item_id": q, "id": q, "po_item_id": q, "item_id": q, "condition": q, "amount": q}]
         for q in (None, "abc", -5, 0, 1e12, "1e400", [], {})]


class Fuzz(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(cls.tmp.name) / "f.db"
        db.UPLOAD_DIR = Path(cls.tmp.name) / "up"
        if db.USE_PG:
            db.PG_SCHEMA = "mis_test"
            db.pg_reset()
        conn = db.connect(); db.init(conn)
        with db.tx(conn):
            seed.structure(conn, PASSWORD)
        conn.close()
        from app.main import app
        cls.c = TestClient(app, raise_server_exceptions=False)
        cls.tok = {}
        for w in ROLES:
            r = cls.c.post("/api/login", json={"email": w + "@navyacon.com", "password": PASSWORD})
            cls.tok[w] = {"Authorization": "Bearer " + r.json()["token"]}
        # one live record of each kind, so ids in paths are real
        H = cls.tok
        L = cls.c.get("/api/lookups", headers=H["proc"]).json()
        site = next(s["id"] for s in L["sites"] if s["code"] == "GCB")
        i = cls.c.post("/api/indents", headers=H["site1"], json={"site_id": site, "required_date": soon, "items": [{"description": "Cement", "unit": "bag", "quantity": 10}], "submit": True}).json()
        cls.c.post("/api/indents/%s/approve" % i["id"], headers=H["pm"], json={"remarks": "ok"})
        i = cls.c.get("/api/indents/" + i["id"], headers=H["proc"]).json()
        v = L["vendors"][0]["id"]
        p = cls.c.post("/api/pos", headers=H["proc"], json={"indent_id": i["id"], "site_id": site, "vendor_id": v, "delivery_date": soon, "remarks": "r", "quotation_declaration": "Rate contract",
                                                             "items": [{"indent_item_id": i["items"][0]["id"], "description": "Cement", "unit": "bag", "quantity": 10, "rate": 400, "gst_pct": 18}]}).json()
        p = cls.c.post("/api/pos/%s/issue" % p["id"], headers=H["proc"]).json()
        g = cls.c.post("/api/receipts", headers=H["store1"], json={"po_id": p["id"], "remarks": "r", "lines": [{"po_item_id": p["items"][0]["id"], "quantity": 2}]}).json()
        up = cls.c.post("/api/documents", headers=H["store1"], files={"file": ("bill.pdf", io.BytesIO(b"%PDF-1.4 x"), "application/pdf")}, data={"category": "bill"}).json()
        lp = cls.c.post("/api/local", headers=H["store1"], json={"site_id": site, "vendor_name": "Shop", "bill_no": "1", "bill_date": dt.date.today().isoformat(), "reason": "urgent",
                                                                  "items": [{"description": "Nails", "unit": "kg", "quantity": 1, "amount": 100}], "photo_ids": [up.get("id")], "document_ids": [up.get("id")]}).json()
        cls.ids = {"iid": i["id"], "pid": p["id"], "gid": g.get("id", "x"), "lid": lp.get("id", "x"), "did": up.get("id", "x"), "uid": L["people"][0]["id"],
                   "sid": site, "oid": L["offices"][0]["id"], "vid": v, "key": "storekeeper", "kind": "po", "rid": p["id"], "etype": "po", "eid": p["id"]}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def paths(self):
        from app.main import app
        for r in app.routes:
            if not getattr(r, "path", "").startswith("/api/") or not hasattr(r, "methods"):
                continue
            for m in r.methods - {"HEAD", "OPTIONS"}:
                yield m, r.path

    def fill(self, path, bad=False):
        out = path
        for k, v in self.ids.items():
            out = out.replace("{%s}" % k, "zz-missing" if bad else v)
        return out

    def setUp(self):
        self.fails = []

    def tearDown(self):
        if self.fails:
            seen, uniq = set(), []
            for f in self.fails:
                k = f.split(" -> ")[0].rsplit(" ", 1)[0] + f.split(" -> ")[-1][:80]
                if k not in seen:
                    seen.add(k); uniq.append(f)
            self.fail("%d server errors:\n%s" % (len(self.fails), "\n".join(uniq[:60])))

    def check(self, who, m, path, **kw):
        r = self.c.request(m, path, headers=self.tok.get(who, {}), **kw)
        if r.status_code >= 500:
            self.fails.append("%s %s %s %s -> %s %s" % (who, m, path, kw.get("json"), r.status_code, r.text[:120]))

    def test_every_endpoint_every_role(self):
        actions = {"indents": ["submit", "approve", "return", "reject", "escalate", "take-over", "assign", "dispatch", "close-short", "cancel", "nope"],
                   "pos": ["submit", "approve", "reject", "escalate", "take-over", "issue", "amend", "cancel", "close", "link-indent", "nope"],
                   "local": ["approve", "reject", "take-over", "nope"]}
        for m, path in self.paths():
            if path == "/api/documents" and m == "POST":
                continue
            variants = [path]
            if "{action}" in path:
                kind = path.split("/")[2]
                variants = [path.replace("{action}", a) for a in actions.get(kind, ["nope"])]
            for p in variants:
                for who, bad in itertools.product(ROLES + ("nobody",), (False, True)):
                    url = self.fill(p, bad)
                    if m in ("GET", "DELETE"):
                        self.check(who, m, url)
                    else:
                        self.check(who, m, url, json={})

    def test_junk_bodies(self):
        writes = [(m, p) for m, p in self.paths() if m in ("POST", "PUT") and p != "/api/documents"]
        for m, path in writes:
            path = path.replace("{action}", "submit") if "{action}" in path else path
            url = self.fill(path)
            for who in ("site1", "proc", "admin"):
                for j in JUNK:                                       # every field at once with the same junk
                    self.check(who, m, url, json={f: j for f in FIELDS})
                for f in FIELDS:                                     # and each field alone with the likeliest breakers
                    for j in ("abc", [], {"a": 1}, -1):
                        self.check(who, m, url, json={f: j})
                for its in ITEMS:
                    self.check(who, m, url, json={"items": its, "lines": its, "site_id": self.ids["sid"], "indent_id": self.ids["iid"], "po_id": self.ids["pid"]})
                for raw in (b"not json", b"[]", b"null", b"123"):
                    r = self.c.request(m, url, headers=dict(self.tok[who], **{"Content-Type": "application/json"}), content=raw)
                    if r.status_code >= 500:
                        self.fails.append("%s %s raw %r -> %s" % (who, url, raw, r.status_code))

    def test_uploads(self):
        for name, blob, data in (("a.exe", b"MZ", {}), ("a.pdf", b"", {}), ("a.pdf", b"%PDF", {"entity_type": "po", "entity_id": "zz"}),
                                 ("a.pdf", b"%PDF", {"entity_type": "nope", "entity_id": self.ids["pid"]}), ("a.pdf", b"%PDF", {"entity_type": "po", "entity_id": self.ids["pid"], "item_id": "zz"}),
                                 ("a.pdf", b"%PDF", {"entity_type": "indent", "entity_id": self.ids["iid"], "item_id": "zz"})):
            for who in ROLES:
                r = self.c.post("/api/documents", headers=self.tok[who], files={"file": (name, io.BytesIO(blob), "application/pdf")}, data=data)
                if r.status_code >= 500:
                    self.fails.append("%s upload %s %s -> %s" % (who, name, data, r.status_code))

    def test_query_params(self):
        for q in ("", "a", "%", "_", "'", "x" * 500, "%00"):
            for who in ROLES:
                self.check(who, "GET", "/api/search?q=" + q)
        for who in ROLES:
            self.check(who, "GET", "/api/events?limit=-5")
            self.check(who, "GET", "/api/events?limit=abc")
            self.check(who, "GET", "/api/pdf/po/%s?ticket=junk" % self.ids["pid"])
            self.check(who, "GET", "/api/pdf/nope/x")


if __name__ == "__main__":
    unittest.main()
