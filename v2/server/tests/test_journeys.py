"""End-to-end journeys through the real API, one per scenario in the onboarding note
(section 7). Each run builds a fresh database in a temp folder."""
import datetime as dt
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import db, seed

PASSWORD = os.environ.get("MIS_SEED_PASSWORD", "Local-test-9a")
soon = lambda n=10: (dt.date.today() + dt.timedelta(days=n)).isoformat()


class Journey(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(cls.tmp.name) / "t.db"
        db.UPLOAD_DIR = Path(cls.tmp.name) / "up"
        if db.USE_PG:                      # run against Postgres in a throwaway schema, never the real one
            db.PG_SCHEMA = "mis_test"
            db.pg_reset()
        conn = db.connect(); db.init(conn)
        with db.tx(conn):
            seed.structure(conn, PASSWORD)
        conn.close()
        from app.main import app
        cls.c = TestClient(app)
        cls.tok = {}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    # -- helpers
    def as_(self, who):
        email = who if "@" in who else who + "@navyacon.com"
        if email not in self.tok:
            r = self.c.post("/api/login", json={"email": email, "password": PASSWORD})
            self.assertEqual(r.status_code, 200, r.text)
            self.tok[email] = {"Authorization": "Bearer " + r.json()["token"]}
        return self.tok[email]

    def call(self, who, method, path, ok=True, **kw):
        r = self.c.request(method, "/api" + path, headers=self.as_(who), **kw)
        if ok:
            self.assertEqual(r.status_code, 200, "%s %s -> %s" % (method, path, r.text))
        return r

    def refused(self, who, method, path, contains=None, **kw):
        r = self.call(who, method, path, ok=False, **kw)
        self.assertGreaterEqual(r.status_code, 400, "expected a refusal: %s %s" % (method, path))
        if contains:
            self.assertIn(contains.lower(), r.json()["detail"].lower())
        return r

    def site(self, code):
        return next(s["id"] for s in self.call("md", "GET", "/lookups").json()["sites"] if s["code"] == code)

    def vendor(self):
        return self.call("md", "GET", "/lookups").json()["vendors"][0]["id"]

    def indent(self, who="site1", site="GCB", items=None, submit=True):
        items = items or [{"description": "OPC cement", "unit": "bag", "quantity": 100}, {"description": "Sand", "unit": "cum", "quantity": 10}]
        r = self.call(who, "POST", "/indents", json={"site_id": self.site(site), "required_date": soon(), "items": items, "submit": submit, "allow_duplicate": True})
        return r.json()

    def approved_indent(self, **kw):
        i = self.indent(**kw)
        self.call("pm", "POST", "/indents/%s/approve" % i["id"], json={"remarks": "ok"})
        return self.call("proc", "GET", "/indents/" + i["id"]).json()

    def po(self, who, ind, qty=100, rate=300, declaration="Rate contract", item=0, **extra):
        it = ind["items"][item]
        body = {"indent_id": ind["id"], "vendor_id": self.vendor(), "delivery_date": soon(5), "remarks": "Deliver to gate",
                "quotation_declaration": declaration, "items": [{"indent_item_id": it["id"], "quantity": qty, "rate": rate, "gst_pct": 18}]}
        body.update(extra)
        return self.call(who, "POST", "/pos", json=body).json()

    # -- 1. the full journey
    def test_01_full_journey(self):
        i = self.approved_indent()
        self.assertTrue(i["number"].startswith("NC-IND-GCB-"))
        p = self.po("proc", i, qty=100, rate=300)                       # Rs 35,400: within proc limit
        self.assertIn("issue", p["actions"])
        p = self.call("proc", "POST", "/pos/%s/issue" % p["id"]).json()
        self.assertEqual(p["status"], "issued"); self.assertTrue(p["number"].startswith("NC-PO-HYD-"))
        g = self.call("store1", "POST", "/receipts", json={"po_id": p["id"], "remarks": "all in", "lines": [{"po_item_id": p["items"][0]["id"], "quantity": 100}]}).json()
        self.assertTrue(g["number"].startswith("NC-GRN-GCB-"))
        for kind, rid in (("grn", g["id"]), ("po", p["id"]), ("indent", i["id"])):
            r = self.call("proc", "GET", "/pdf/%s/%s" % (kind, rid))
            self.assertTrue(r.content.startswith(b"%PDF"), kind)
            self.assertIn("inline", r.headers["content-disposition"])
        self.assertIn("attachment", self.call("proc", "GET", "/pdf/grn/%s?download=1" % g["id"]).headers["content-disposition"])
        self.call("proc", "GET", "/pdf/nope/x", ok=False)
        p = self.call("proc", "GET", "/pos/" + p["id"]).json()
        self.assertEqual(p["status"], "fulfilled")
        self.call("proc", "POST", "/pos/%s/close" % p["id"], json={"remarks": "done"})
        ind = self.call("proc", "GET", "/indents/" + i["id"]).json()
        self.assertEqual(ind["status"], "in_procurement")     # sand is still open
        self.call("proc", "POST", "/indents/%s/close-short" % i["id"], json={"remarks": "sand bought locally"})
        self.assertEqual(self.call("site1", "GET", "/indents/" + i["id"]).json()["status"], "completed")
        notes = [n["text"] for n in self.call("site1", "GET", "/notifications").json()]
        self.assertTrue(any("approved" in t for t in notes))

    def test_01b_site_delete_and_item_files(self):
        i = self.indent(submit=False)
        self.assertTrue(i["items"][0]["id"])
        up = self.call("site1", "POST", "/documents", data={"entity_type": "indent", "entity_id": i["id"], "category": "specification", "item_id": i["items"][0]["id"]}, files={"file": ("spec.txt", b"hello", "text/plain")}).json()
        self.assertEqual(up["item_id"], i["items"][0]["id"])
        self.refused("site1", "POST", "/documents", "item", data={"entity_type": "indent", "entity_id": i["id"], "item_id": "nope"}, files={"file": ("a.txt", b"x", "text/plain")})
        site = self.call("admin", "POST", "/admin/sites", json={"code": "ZZZ", "name": "Scratch", "office_id": self.call("admin", "GET", "/lookups").json()["offices"][0]["id"], "budget": 0}).json()
        self.call("admin", "DELETE", "/admin/sites/" + site["id"])
        used = self.call("admin", "GET", "/lookups").json()["sites"][0]["id"]
        self.refused("admin", "DELETE", "/admin/sites/" + used, "inactive")

    # -- 2. above the limit goes to the MD
    def test_02_po_above_limit(self):
        i = self.approved_indent(items=[{"description": "TMT steel", "unit": "kg", "quantity": 3000}])
        p = self.po("proc", i, qty=3000, rate=64)                       # about Rs 2.2 lakh
        self.refused("proc", "POST", "/pos/%s/issue" % p["id"], "limit")
        p = self.call("proc", "POST", "/pos/%s/submit" % p["id"]).json()
        md = next(x for x in self.call("md", "GET", "/lookups").json()["people"] if x["role"] == "md")["id"]
        self.assertEqual(p["waiting_on"], md)
        self.refused("proc", "POST", "/pos/%s/approve" % p["id"], json={"remarks": "x"})
        self.refused("md", "POST", "/pos/%s/reject" % p["id"], "remarks", json={"remarks": ""})
        self.call("md", "POST", "/pos/%s/reject" % p["id"], json={"remarks": "Negotiate the rate"})
        p = self.call("proc", "GET", "/pos/" + p["id"]).json()
        self.assertEqual(p["status"], "draft"); self.assertEqual(p["last_remarks"], "Negotiate the rate")
        self.call("proc", "POST", "/pos/%s/submit" % p["id"])
        self.call("md", "POST", "/pos/%s/approve" % p["id"], json={"remarks": "Approved at 64"})
        p = self.call("proc", "POST", "/pos/%s/issue" % p["id"]).json()
        self.assertEqual(p["status"], "issued")

    # -- 3. PM returns, engineer revises
    def test_03_return_and_revise(self):
        i = self.indent()
        self.refused("pm", "POST", "/indents/%s/return" % i["id"], "remarks", json={"remarks": ""})
        self.call("pm", "POST", "/indents/%s/return" % i["id"], json={"remarks": "Give the brand"})
        d = self.call("site1", "GET", "/indents/" + i["id"]).json()
        self.assertEqual(d["status"], "returned_for_revision"); self.assertEqual(d["last_remarks"], "Give the brand")
        self.refused("site2", "PUT", "/indents/" + i["id"], json={"items": []})
        r = self.call("site1", "PUT", "/indents/" + i["id"], json={"site_id": d["site_id"], "required_date": soon(), "items": [{"description": "OPC 53 cement, Ultratech", "unit": "bag", "quantity": 100}], "submit": True}).json()
        self.assertEqual(r["status"], "pending_approval"); self.assertEqual(r["number"], i["number"])

    # -- 4. PM's own indent goes to the MD
    def test_04_pm_own_indent(self):
        i = self.indent("pm", items=[{"description": "Paint", "unit": "ltr", "quantity": 50}])
        self.assertEqual(i["waiting_on_name"], "Managing Director")
        self.refused("pm", "POST", "/indents/%s/approve" % i["id"], json={"remarks": "me"})
        self.call("md", "POST", "/indents/%s/approve" % i["id"], json={"remarks": "fine"})
        self.assertEqual(self.call("pm", "GET", "/indents/" + i["id"]).json()["status"], "approved")

    # -- 5. escalate, MD returns, PM told
    def test_05_escalate(self):
        i = self.indent()
        self.refused("pm", "POST", "/indents/%s/escalate" % i["id"], "remarks", json={"remarks": ""})
        self.call("pm", "POST", "/indents/%s/escalate" % i["id"], json={"remarks": "Needs your view on cost"})
        self.refused("pm", "POST", "/indents/%s/approve" % i["id"], json={"remarks": "x"})
        self.call("md", "POST", "/indents/%s/return" % i["id"], json={"remarks": "Reduce quantities"})
        self.assertTrue(any("returned" in n["text"] for n in self.call("pm", "GET", "/notifications").json()))
        top = self.indent("pm", items=[{"description": "Tiles", "unit": "sqm", "quantity": 5}])    # waits on the MD, who has nobody above
        self.refused("md", "POST", "/indents/%s/escalate" % top["id"], "nobody", json={"remarks": "x"})

    # -- 6. clerk cannot issue directly
    def test_06_clerk(self):
        i = self.approved_indent()
        clerk = self.call("clerk1", "GET", "/me").json()["id"]
        self.refused("clerk1", "POST", "/pos", "not assigned", json={"indent_id": i["id"], "vendor_id": self.vendor(), "items": []})
        self.call("proc", "POST", "/indents/%s/assign" % i["id"], json={"buyer_id": clerk})
        p = self.po("clerk1", i, qty=10, rate=100)
        self.assertNotIn("issue", p["actions"])
        self.refused("clerk1", "POST", "/pos/%s/issue" % p["id"])
        p = self.call("clerk1", "POST", "/pos/%s/submit" % p["id"]).json()
        self.assertEqual(p["waiting_on_name"], "Procurement Manager")       # nearest above who covers Rs 1,180

    # -- 7. quotation or declaration
    def test_07_quotation(self):
        i = self.approved_indent()
        p = self.po("proc", i, qty=10, rate=100, declaration="")
        self.refused("proc", "POST", "/pos/%s/issue" % p["id"], "quotation")
        up = self.call("proc", "POST", "/documents", files={"file": ("q.pdf", io.BytesIO(b"%PDF-1.4 test"), "application/pdf")}, data={"entity_type": "po", "entity_id": p["id"], "category": "quotation"})
        self.assertEqual(up.status_code, 200)
        self.assertEqual(self.call("proc", "POST", "/pos/%s/issue" % p["id"]).json()["status"], "issued")
        self.refused("proc", "POST", "/documents", "not allowed", files={"file": ("x.exe", io.BytesIO(b"MZ"), "application/octet-stream")})

    # -- 8. part receipt, damage, short-close, GRN sequence
    def test_08_receipts(self):
        i = self.approved_indent()
        p = self.call("proc", "POST", "/pos/%s/issue" % self.po("proc", i, qty=100, rate=100)["id"]).json()
        it = p["items"][0]["id"]
        self.refused("store1", "POST", "/receipts", "photo", json={"po_id": p["id"], "lines": [{"po_item_id": it, "quantity": 10}]})
        self.refused("store1", "POST", "/receipts", "describe", json={"po_id": p["id"], "remarks": "x", "lines": [{"po_item_id": it, "quantity": 10, "condition": "damaged"}]})
        self.refused("store1", "POST", "/receipts", "outstanding", json={"po_id": p["id"], "remarks": "x", "lines": [{"po_item_id": it, "quantity": 101}]})
        self.refused("site1", "POST", "/receipts", json={"po_id": p["id"], "remarks": "x", "lines": [{"po_item_id": it, "quantity": 1}]})
        g1 = self.call("store1", "POST", "/receipts", json={"po_id": p["id"], "remarks": "first truck", "lines": [{"po_item_id": it, "quantity": 40.5, "condition": "damaged", "note": "torn bags"}]}).json()
        g2 = self.call("store1", "POST", "/receipts", json={"po_id": p["id"], "remarks": "second", "lines": [{"po_item_id": it, "quantity": 20}]}).json()
        self.assertEqual(int(g2["number"][-4:]), int(g1["number"][-4:]) + 1)
        self.assertEqual(self.call("proc", "GET", "/pos/" + p["id"]).json()["status"], "partially_fulfilled")
        self.assertTrue(any("damaged" in n["text"] for n in self.call("proc", "GET", "/notifications").json()))
        self.refused("proc", "POST", "/pos/%s/amend" % p["id"], "nothing received", json={"remarks": "x"})
        self.call("proc", "POST", "/pos/%s/close" % p["id"], json={"remarks": "Vendor cannot supply the rest"})
        d = self.call("proc", "GET", "/indents/" + i["id"]).json()
        self.assertEqual(d["items"][0]["closed_short"], 80)          # damaged material does not count as received

    # -- 9. dispatch without a PO
    def test_09_dispatch(self):
        i = self.approved_indent(items=[{"description": "Shuttering", "unit": "sheet", "quantity": 20}])
        ln = [{"item_id": i["items"][0]["id"], "quantity": 20}]
        self.refused("proc", "POST", "/indents/%s/dispatch" % i["id"], "notes", json={"lines": ln, "remarks": "", "source": "Kokapet store", "expected_date": soon(2)})
        self.refused("proc", "POST", "/indents/%s/dispatch" % i["id"], "from", json={"lines": ln, "remarks": "x", "expected_date": soon(2)})
        self.refused("proc", "POST", "/indents/%s/dispatch" % i["id"], "expected", json={"lines": ln, "remarks": "x", "source": "Kokapet store"})
        self.call("proc", "POST", "/indents/%s/dispatch" % i["id"], json={"lines": ln, "remarks": "Two trucks", "source": "Kokapet store", "expected_date": soon(2)})
        d = self.call("proc", "GET", "/indents/" + i["id"]).json()
        self.assertEqual((d["stage"], d["dispatch_source"]), ("dispatched", "Kokapet store"))
        self.assertTrue(any(r["kind"] == "dispatch" for r in self.call("store1", "GET", "/receivable").json()))
        self.call("store1", "POST", "/receipts", json={"indent_id": i["id"], "remarks": "received", "lines": [{"item_id": i["items"][0]["id"], "quantity": 20}]})
        self.assertEqual(self.call("proc", "GET", "/indents/" + i["id"]).json()["status"], "completed")

    # -- 10. amending past the limit
    def test_10_amend(self):
        i = self.approved_indent(items=[{"description": "Cement", "unit": "bag", "quantity": 1000}])
        p = self.call("proc", "POST", "/pos/%s/issue" % self.po("proc", i, qty=100, rate=300)["id"]).json()
        self.call("proc", "POST", "/pos/%s/amend" % p["id"], json={"remarks": "Quantity increased"})
        self.call("proc", "PUT", "/pos/" + p["id"], json={"vendor_id": self.vendor(), "delivery_date": soon(5), "remarks": "x", "quotation_declaration": "y", "items": [{"indent_item_id": i["items"][0]["id"], "quantity": 900, "rate": 300, "gst_pct": 18}]})
        self.refused("proc", "POST", "/pos/%s/issue" % p["id"], "limit")
        self.assertEqual(self.call("proc", "POST", "/pos/%s/submit" % p["id"]).json()["waiting_on_name"], "Managing Director")

    # -- 11. PO with no indent, linked later
    def test_11_no_indent(self):
        body = {"site_id": self.site("GCB"), "vendor_id": self.vendor(), "delivery_date": soon(), "remarks": "urgent", "quotation_declaration": "phone quote",
                "items": [{"description": "Wire mesh", "unit": "sheet", "quantity": 5, "rate": 100, "gst_pct": 18}]}
        p = self.call("proc", "POST", "/pos", json=body).json()
        self.assertNotIn("issue", p["actions"])
        self.refused("proc", "POST", "/pos/%s/submit" % p["id"], "reason")
        body["no_indent_reason"] = "Needed for tomorrow's pour"
        self.call("proc", "PUT", "/pos/" + p["id"], json=body)
        self.call("proc", "POST", "/pos/%s/submit" % p["id"])
        self.call("md", "POST", "/pos/%s/approve" % p["id"], json={"remarks": "ok"})
        p = self.call("proc", "POST", "/pos/%s/issue" % p["id"]).json()
        i = self.approved_indent(items=[{"description": "Wire mesh", "unit": "sheet", "quantity": 5}])
        p = self.call("proc", "POST", "/pos/%s/link-indent" % p["id"], json={"indent_id": i["id"]}).json()
        self.assertEqual(p["indent_id"], i["id"])

    # -- 12. local purchase
    def test_12_local_purchase(self):
        up = lambda: self.call("store1", "POST", "/documents", files={"file": ("bill.jpg", io.BytesIO(b"\xff\xd8\xff"), "image/jpeg")}, data={"category": "bill"}).json()["id"]
        body = lambda amt, docs: {"site_id": self.site("GCB"), "vendor_name": "Hardware", "bill_no": "B1", "bill_date": dt.date.today().isoformat(), "document_ids": docs, "items": [{"description": "Wire", "unit": "kg", "quantity": 2, "amount": amt}]}
        self.refused("store1", "POST", "/local", "limit", json=body(10001, [up()]))
        self.refused("store1", "POST", "/local", "bill", json=body(500, []))
        self.refused("site1", "POST", "/local", json=body(500, [up()]))
        lp = self.call("store1", "POST", "/local", json=body(9500, [up()])).json()
        self.assertEqual(lp["waiting_on_name"], "Project Manager"); self.assertRegex(lp["number"], r"^NC-LP-[A-Z0-9]+-\d{4}-\d{4}$")
        self.refused("store1", "POST", "/local/%s/approve" % lp["id"], json={"remarks": "me"})
        self.call("pm", "POST", "/local/%s/approve" % lp["id"], json={"remarks": "ok"})
        self.assertTrue(any(lp["number"] in n["text"] for n in self.call("md", "GET", "/notifications").json()))
        # A bill with no PO counts in "ordered this month"; only its total is needed.
        month = lambda: self.call("md", "GET", "/dashboard").json()["more"]["local_value_month"]
        before = month()
        only_total = body(0, [up()]); only_total["items"] = []; only_total["bill_total"] = 1200.50
        lp2 = self.call("store1", "POST", "/local", json=only_total).json()
        self.assertEqual(lp2["total"], 1200.50)
        self.assertEqual(month(), before + 1200.50)
        self.call("pm", "POST", "/local/%s/reject" % lp2["id"], json={"remarks": "no"})
        self.assertEqual(month(), before)

    def test_12b_read_a_bill(self):
        did = self.call("store1", "POST", "/documents", files={"file": ("bill.jpg", io.BytesIO(b"\xff\xd8\xff"), "image/jpeg")}, data={"category": "bill"}).json()["id"]
        text = "Sri Lakshmi Hardware\nInvoice No: INV-204\nDate: 12/12/2026\nSub Total 1,000.00\nGST 180.00\nGrand Total Rs. 1,180.00"
        bill = self.call("store1", "POST", "/local/read-bill", json={"document_id": did, "text": text}).json()["bill"]
        self.assertEqual((bill["total"], bill["bill_no"], bill["bill_date"]), (1180.0, "INV-204", "2026-12-12"))
        self.assertIn("error", self.call("store1", "POST", "/local/read-bill", json={"document_id": did}).json())   # a photo's text must come from the browser
        self.refused("site1", "POST", "/local/read-bill", json={"document_id": did, "text": text})   # not someone who records purchases
        self.refused("proc", "POST", "/local/read-bill", json={"document_id": did, "text": text})    # not their own upload

    # -- 13. each role tries what it must not
    def test_13_refusals_and_visibility(self):
        i = self.indent("site1", "GCB")
        self.refused("proc", "POST", "/indents", json={"site_id": self.site("GCB"), "items": []})            # not allowed to raise indents
        self.refused("site1", "POST", "/pos", json={"site_id": self.site("GCB")})
        self.refused("site1", "GET", "/org")                                                                 # the people list is for admins
        self.refused("store1", "GET", "/structure-check")
        self.assertEqual(self.call("admin", "GET", "/org").status_code, 200)
        self.refused("site1", "POST", "/admin/users", json={"name": "x"})
        self.refused("store1", "POST", "/indents", json={"site_id": self.site("VZG"), "items": []})         # not assigned to that site
        self.refused("site2", "GET", "/indents/" + i["id"])                                                  # a site engineer elsewhere cannot see it
        self.assertEqual(self.call("site1", "GET", "/indents/" + i["id"]).status_code, 200)
        self.refused("site1", "GET", "/events")
        rates = self.call("site1", "GET", "/pos").json()
        self.assertTrue(all(r["total"] is None for r in rates))                                              # site staff do not see rates
        self.refused("site1", "POST", "/indents/%s/approve" % i["id"], json={"remarks": "x"})
        self.refused("site1", "POST", "/indents/nope/approve", json={"remarks": "x"})
        self.assertEqual(self.c.get("/api/indents").status_code, 403)                                         # no token

    # -- 14. admin: reporting line and deactivation
    def test_14_admin(self):
        users = self.call("admin", "GET", "/org").json()["people"]
        by = {u["email"]: u for u in users}
        self.refused("admin", "PUT", "/admin/users/" + by["md@navyacon.com"]["id"], "loop", json={"reports_to": by["pm@navyacon.com"]["id"]})
        self.refused("admin", "POST", "/admin/users", "password", json={"name": "N", "email": "n@x.com", "password": "short", "role_key": "storekeeper"})
        new = self.call("admin", "POST", "/admin/users", json={"name": "New Keeper", "email": "keeper2@navyacon.com", "password": "LongEnough1", "role_key": "storekeeper", "reports_to": by["pm@navyacon.com"]["id"], "site_ids": [self.site("KPH")]}).json()
        self.assertEqual(self.c.post("/api/login", json={"email": "keeper2@navyacon.com", "password": "LongEnough1"}).json()["user"]["name"], "New Keeper")
        i = self.indent("site2", "KPH")                                                                    # waiting on the PM
        pm_id = by["pm@navyacon.com"]["id"]
        self.call("admin", "PUT", "/admin/users/" + pm_id, json={"active": False})
        self.assertEqual(self.call("md", "GET", "/indents/" + i["id"]).json()["waiting_on_name"], "Managing Director")   # work passed up
        self.assertEqual(self.c.post("/api/login", json={"email": "pm@navyacon.com", "password": PASSWORD}).status_code, 403)
        self.call("admin", "PUT", "/admin/users/" + pm_id, json={"active": True})
        self.tok.pop("pm@navyacon.com", None)                                                              # its sessions were ended
        self.refused("admin", "PUT", "/admin/users/" + by["admin@navyacon.com"]["id"], "yourself", json={"active": False})

    def test_99_all_reads_all_roles(self):
        self.indent(); self.approved_indent()
        for who in ("site1", "site2", "store1", "pm", "proc", "clerk1", "md", "admin"):
            for path in ("/me", "/lookups", "/dashboard", "/indents", "/pos", "/receipts", "/receivable", "/local", "/notifications", "/org", "/structure-check", "/reports", "/events", "/vendor-stats", "/catalogue", "/search?q=cem"):
                r = self.call(who, "GET", path, ok=False)
                self.assertLess(r.status_code, 500, "%s %s -> %s %s" % (who, path, r.status_code, r.text))
            for i in self.call(who, "GET", "/indents").json()[:3]:
                self.assertEqual(self.call(who, "GET", "/indents/" + i["id"]).status_code, 200)
            for p in self.call(who, "GET", "/pos").json()[:3]:
                self.assertEqual(self.call(who, "GET", "/pos/" + p["id"]).status_code, 200)

    # -- the written rules of the onboarding document that no scenario above spells out
    def test_17_written_rules(self):
        site, today = self.site("GCB"), dt.date.today()
        mk = lambda items, date=None, who="site1", submit=True: self.call(who, "POST", "/indents", ok=False, json={"site_id": site, "required_date": date or soon(), "items": items, "submit": submit, "allow_duplicate": True})
        good = {"description": "Cement", "unit": "bag", "quantity": 5}
        # rule 2: item with description, unit and quantity above zero; a required date that is not past
        self.assertGreaterEqual(mk([]).status_code, 400)
        self.assertGreaterEqual(mk([dict(good, quantity=0)]).status_code, 400)
        self.assertGreaterEqual(mk([dict(good, unit="")]).status_code, 400)
        self.assertGreaterEqual(mk([dict(good, description="")]).status_code, 400)
        self.assertGreaterEqual(mk([good], date=(today - dt.timedelta(days=2)).isoformat()).status_code, 400)
        self.assertEqual(mk([good], submit=False).status_code, 200)                      # a draft may be incomplete about the date, not the items
        # rule 1: only the creator edits, and only while draft, returned or rejected
        i = self.indent()
        body = {"site_id": site, "required_date": soon(), "items": [good], "submit": False}
        self.refused("site1", "PUT", "/indents/" + i["id"], json=body)                    # pending approval
        self.refused("pm", "PUT", "/indents/" + i["id"], json=body)
        d = self.indent(submit=False)
        self.refused("site2", "PUT", "/indents/" + d["id"], json=body)
        self.call("site1", "PUT", "/indents/" + d["id"], json=body)
        # rule 4: return and reject need a reason
        self.refused("pm", "POST", "/indents/%s/reject" % i["id"], "remarks", json={"remarks": ""})
        self.refused("pm", "POST", "/indents/%s/return" % i["id"], "remarks", json={"remarks": " "})
        # rule 8: every live PO on the same indent counts towards the limit, so splitting does not dodge it
        big = self.approved_indent(items=[{"description": "Steel", "unit": "kg", "quantity": 2000}])
        p1 = self.po("proc", big, qty=500, rate=60, declaration="Rate contract")          # Rs 35,400: under Rs 50,000
        p1 = self.call("proc", "POST", "/pos/%s/issue" % p1["id"]).json()
        p2 = self.po("proc", big, qty=500, rate=60, declaration="Rate contract")          # alone under the limit, together over it
        self.refused("proc", "POST", "/pos/%s/issue" % p2["id"], "limit")
        # rule 11: only the procurement manager (or admin) closes an order
        self.refused("clerk1", "POST", "/pos/%s/close" % p1["id"], json={"remarks": "x"})
        self.refused("proc", "POST", "/pos/%s/close" % p1["id"], "remarks", json={"remarks": ""})
        # scenario 15: Share on WhatsApp only once issued or partly received
        self.assertNotIn("share", self.call("proc", "GET", "/pos/" + p2["id"]).json()["actions"])
        self.assertIn("share", self.call("proc", "GET", "/pos/" + p1["id"]).json()["actions"])
        # scenario 14: search by number only with *, by text, and every list answers
        num = p1["number"]
        self.assertTrue(any(r["title"] == num for r in self.call("proc", "GET", "/search?q=" + num).json()))
        self.assertTrue(self.call("proc", "GET", "/search?q=steel").json())
        # a deactivated person can do nothing at all
        uid = next(x["id"] for x in self.call("admin", "GET", "/org").json()["people"] if x["email"] == "site2@navyacon.com")
        self.call("admin", "PUT", "/admin/users/" + uid, json={"active": False})
        self.refused("site2", "POST", "/indents", json={"site_id": self.site("KPH"), "required_date": soon(), "items": [good]})
        self.call("admin", "PUT", "/admin/users/" + uid, json={"active": True})
        self.tok.pop("site2@navyacon.com", None)                                         # its old session ended with the deactivation

    # -- the tester's briefing: life cycles and the rules not exercised above
    def test_18_briefing(self):
        # indent stages: escalated to MD, then the stage of its purchase order
        i = self.indent()
        self.call("pm", "POST", "/indents/%s/escalate" % i["id"], json={"remarks": "Beyond my budget"})
        self.assertEqual(self.call("md", "GET", "/indents/" + i["id"]).json()["stage"], "escalated")
        self.call("md", "POST", "/indents/%s/approve" % i["id"], json={"remarks": "ok"})
        i = self.call("proc", "GET", "/indents/" + i["id"]).json()
        self.assertEqual(i["stage"], None)
        # rule 6: procurement can escalate an approved indent to the MD; the MD's decision goes back to the creator
        self.refused("site1", "POST", "/indents/%s/escalate" % i["id"], json={"remarks": "x"})
        self.refused("proc", "POST", "/indents/%s/escalate" % i["id"], "remarks", json={"remarks": ""})
        self.call("proc", "POST", "/indents/%s/escalate" % i["id"], json={"remarks": "Rate looks too high for this quantity"})
        d = self.call("md", "GET", "/indents/" + i["id"]).json()
        self.assertEqual((d["status"], d["stage"]), ("pending_approval", "escalated"))
        self.refused("md", "POST", "/indents/%s/return" % i["id"], "remarks", json={"remarks": ""})
        self.call("md", "POST", "/indents/%s/approve" % i["id"], json={"remarks": "Go ahead"})
        self.assertTrue(any("approved" in n["text"] for n in self.call("proc", "GET", "/notifications").json()))
        i = self.call("proc", "GET", "/indents/" + i["id"]).json()
        # rule 10: a PO of zero value is refused; rule 9: only for an approved indent, only by procurement
        self.refused("proc", "POST", "/pos/%s/submit" % self.po("proc", self.approved_indent(), qty=10, rate=0)["id"], "rate")
        draft = self.indent()
        self.refused("proc", "POST", "/pos", json={"indent_id": draft["id"], "vendor_id": self.vendor(), "delivery_date": soon(5), "remarks": "x", "quotation_declaration": "y",
                                                  "items": [{"indent_item_id": draft["items"][0]["id"], "quantity": 1, "rate": 10, "gst_pct": 18}]})
        self.refused("site1", "POST", "/pos", json={"indent_id": i["id"]})
        # PO stages shown on the indent; rule 18: a submitted PO cannot be edited
        p = self.po("proc", i, qty=100, rate=700)                                      # about Rs 82,600: over the limit
        self.assertEqual(self.call("proc", "GET", "/indents/" + i["id"]).json()["stage"], "po_draft")
        self.call("proc", "POST", "/pos/%s/submit" % p["id"])
        self.assertEqual(self.call("proc", "GET", "/indents/" + i["id"]).json()["stage"], "po_pending")
        self.refused("proc", "PUT", "/pos/" + p["id"], json={"remarks": "sneaky edit"})
        self.call("md", "POST", "/pos/%s/approve" % p["id"], json={"remarks": "ok"})
        self.assertEqual(self.call("proc", "GET", "/indents/" + i["id"]).json()["stage"], "po_approved")
        p = self.call("proc", "POST", "/pos/%s/issue" % p["id"]).json()
        self.assertEqual(self.call("proc", "GET", "/indents/" + i["id"]).json()["stage"], "po_issued")
        # rule 22: partially damaged needs a description too; procurement is told
        it = p["items"][0]["id"]
        self.refused("store1", "POST", "/receipts", "describe", json={"po_id": p["id"], "remarks": "x", "lines": [{"po_item_id": it, "quantity": 10, "condition": "partially_damaged"}]})
        self.call("store1", "POST", "/receipts", json={"po_id": p["id"], "remarks": "x", "lines": [{"po_item_id": it, "quantity": 10, "condition": "partially_damaged", "note": "Edges chipped"}]})
        # rule 24 and 25: fulfilled by itself; only then closed, by the procurement manager with remarks
        self.call("store1", "POST", "/receipts", json={"po_id": p["id"], "remarks": "rest", "lines": [{"po_item_id": it, "quantity": 90}]})
        self.assertEqual(self.call("proc", "GET", "/pos/" + p["id"]).json()["status"], "fulfilled")
        self.refused("clerk1", "POST", "/pos/%s/close" % p["id"], json={"remarks": "x"})
        self.call("proc", "POST", "/pos/%s/close" % p["id"], json={"remarks": "All received"})
        # rule 15 and scenario 1: a PO issued directly tells the MD
        j = self.approved_indent()
        q = self.po("proc", j, qty=10, rate=100)
        self.call("proc", "POST", "/pos/%s/issue" % q["id"])
        self.assertTrue(any("issued" in n["text"].lower() for n in self.call("md", "GET", "/notifications").json()))
        # cancelling a draft frees the indent for a new PO
        r = self.po("proc", j, qty=5, rate=100)
        self.call("proc", "POST", "/pos/%s/cancel" % r["id"], json={"remarks": "Wrong vendor"})
        self.assertEqual(self.call("proc", "GET", "/pos/" + r["id"]).json()["status"], "cancelled")
        self.assertEqual(self.po("proc", j, qty=5, rate=100)["status"], "draft")

    # -- insights
    def test_15_insights(self):
        i = self.approved_indent()
        # comments: visible to those who can see the record, notify the people involved
        r = self.call("site1", "POST", "/comments/indent/" + i["id"], json={"body": "Please deliver before Friday"})
        self.assertEqual(r.json()[-1]["body"], "Please deliver before Friday")
        self.refused("site1", "POST", "/comments/indent/" + i["id"], json={"body": "  "}, contains="comment")
        self.assertEqual(len(self.call("proc", "GET", "/indents/" + i["id"]).json()["comments"]), 1)
        # search finds it by number and by material
        hits = self.call("proc", "GET", "/search?q=" + i["number"]).json()
        self.assertTrue(any(h["link"].endswith(i["id"]) for h in hits))
        self.assertEqual(self.call("proc", "GET", "/search?q=a").json(), [])
        # catalogue lists materials already in use
        self.assertIn("OPC cement", [c["description"] for c in self.call("site1", "GET", "/catalogue").json()])
        # duplicate makes a new draft owned by the caller
        d = self.call("site1", "POST", "/indents/%s/duplicate" % i["id"]).json()
        self.assertEqual(d["status"], "draft"); self.assertEqual(len(d["items"]), len(i["items"])); self.assertNotEqual(d["id"], i["id"])
        # budgets: managers see them, a site engineer does not
        self.refused("site1", "GET", "/budgets")
        rows = self.call("md", "GET", "/budgets").json()
        self.assertTrue(all("committed" in b for b in rows))
        # vendor stats are keyed by vendor
        self.assertIn(self.vendor(), self.call("proc", "GET", "/vendor-stats").json())

    # -- accounts
    def test_16_accounts(self):
        pw = "Newpass123"
        # sign up makes a request: no sign-in until an administrator approves it
        r = self.c.post("/api/signup", json={"name": "Ravi Kumar", "email": "ravi@navyacon.com", "username": "ravi.k", "password": pw, "confirm": pw})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["pending"]); self.assertNotIn("token", r.json())
        blocked = self.c.post("/api/login", json={"identifier": "ravi.k", "password": pw})
        self.assertEqual(blocked.status_code, 403); self.assertIn("waiting for approval", blocked.json()["detail"])
        self.assertEqual(self.c.post("/api/signup", json={"name": "Dup", "email": "RAVI@navyacon.com", "password": pw}).status_code, 400)
        self.assertEqual(self.c.post("/api/signup", json={"name": "Weak", "email": "w@navyacon.com", "password": "short"}).status_code, 400)
        people = self.call("admin", "GET", "/org").json()["people"]
        p = next(x for x in people if x["email"] == "ravi@navyacon.com")
        self.assertTrue(p["signup_pending"] and not p["active"])
        self.assertTrue(any("asked for an account" in n["text"] for n in self.call("admin", "GET", "/notifications").json()))
        # the administrator approves it, and only then can they sign in
        ok = self.call("admin", "PUT", "/admin/users/" + p["id"], json={"active": True, "role_key": "site_engineer"})
        self.assertEqual(ok.status_code, 200, ok.text)
        # sign in with the username, then with the email
        for ident in ("ravi.k", "RAVI@navyacon.com"):
            r = self.c.post("/api/login", json={"identifier": ident, "password": pw})
            self.assertEqual(r.status_code, 200, r.text)
        tok = {"Authorization": "Bearer " + r.json()["token"]}
        # profile: set a new username, taken names are refused
        self.assertEqual(self.c.put("/api/me/profile", headers=tok, json={"username": "ravi.site"}).status_code, 200)
        self.assertEqual(self.c.put("/api/me/profile", headers=tok, json={"username": "bad name"}).status_code, 400)
        self.assertEqual(self.c.put("/api/me/profile", headers=tok, json={"email": "new@navyacon.com"}).status_code, 400)  # needs current password
        self.assertEqual(self.c.put("/api/me/profile", headers=tok, json={"email": "new@navyacon.com", "current_password": pw}).status_code, 200)
        self.assertEqual(self.c.post("/api/login", json={"identifier": "new@navyacon.com", "password": pw}).status_code, 200)
        # change password
        self.assertEqual(self.c.post("/api/me/password", headers=tok, json={"current": "wrong", "new": "Another456"}).status_code, 400)
        self.assertEqual(self.c.post("/api/me/password", headers=tok, json={"current": pw, "new": "Another456"}).status_code, 200)
        self.assertEqual(self.c.post("/api/login", json={"identifier": "ravi.site", "password": "Another456"}).status_code, 200)
        # reset request reaches the admins; an admin-set password must be changed at next sign-in
        self.assertEqual(self.c.post("/api/password-reset-request", json={"identifier": "ravi.site"}).status_code, 200)
        self.assertTrue(any("password reset" in n["text"] for n in self.call("admin", "GET", "/notifications").json()))
        self.call("admin", "PUT", "/admin/users/" + p["id"], json={"password": "Temp12345"})
        me = self.c.post("/api/login", json={"identifier": "ravi.site", "password": "Temp12345"}).json()
        self.assertTrue(me["user"]["must_change_password"])
        t2 = {"Authorization": "Bearer " + me["token"]}
        self.assertEqual(self.c.get("/api/indents", headers=t2).status_code, 403)       # must change the password first
        self.assertEqual(self.c.get("/api/me", headers=t2).status_code, 200)

    # -- defects of 7 Dec
    def test_20_duplicate_indent(self):
        items = [{"description": "Binding wire", "unit": "kg", "quantity": 25}]
        self.indent(items=items)
        r = self.call("site1", "POST", "/indents", ok=False, json={"site_id": self.site("GCB"), "required_date": soon(), "items": items, "submit": True})
        self.assertTrue(r.json()["detail"].startswith("DUPLICATE"))
        self.refused("site1", "POST", "/indents", "negative", json={"site_id": self.site("GCB"), "required_date": soon(), "items": [{"description": "x", "unit": "kg", "quantity": -1}]})
        self.refused("site1", "POST", "/indents", "years", json={"site_id": self.site("GCB"), "required_date": soon(1000), "items": items, "allow_duplicate": True})

    def test_21_reverse_receipt(self):
        i = self.approved_indent(items=[{"description": "Gravel", "unit": "cum", "quantity": 30}])
        p = self.call("proc", "POST", "/pos/%s/issue" % self.po("proc", i, qty=30, rate=100)["id"]).json()
        g = self.call("store1", "POST", "/receipts", json={"po_id": p["id"], "remarks": "all", "lines": [{"po_item_id": p["items"][0]["id"], "quantity": 30}]}).json()
        self.assertEqual(self.call("proc", "GET", "/pos/" + p["id"]).json()["status"], "fulfilled")
        self.refused("store1", "POST", "/receipts/%s/reverse" % g["id"], json={"remarks": "wrong PO"})
        self.call("proc", "POST", "/receipts/%s/reverse" % g["id"], json={"remarks": "Booked against the wrong PO"})
        self.assertEqual(self.call("proc", "GET", "/pos/" + p["id"]).json()["status"], "issued")
        self.assertTrue(self.call("proc", "GET", "/receipts/" + g["id"]).json()["reversed_at"])

    def test_22_admin_checks(self):
        self.refused("admin", "POST", "/vendors", "gstin", json={"name": "ZZ Bad GST", "gstin": "36AABCG5678M1Z9"})
        self.refused("admin", "POST", "/vendors", "10-digit", json={"name": "ZZ Bad phone", "phone": "12345"})
        self.call("admin", "POST", "/vendors", json={"name": "ZZ Good", "gstin": "27AAPFU0939F1ZV", "phone": "+91 98480 12345"})
        self.refused("admin", "POST", "/vendors", "already", json={"name": "zz good"})
        self.refused("admin", "PUT", "/admin/roles/new", "key", json={"name": "ZZ", "permissions": []})
        self.call("admin", "PUT", "/admin/roles/new", json={"key": "zz_role", "name": "ZZ role", "permissions": []})
        self.call("admin", "DELETE", "/admin/roles/zz_role")
        u = self.call("admin", "GET", "/org").json()["people"][0]["id"]
        self.refused("admin", "PUT", "/admin/users/" + u, "negative", json={"po_limit": -5})
        self.assertTrue(any(e["type"].startswith("admin.") for e in self.call("admin", "GET", "/events").json()))

    def test_24_clerk_and_structure(self):
        self.refused("clerk1", "GET", "/reports")
        self.refused("clerk1", "GET", "/events")
        self.assertEqual(self.call("proc", "GET", "/reports").status_code, 200)
        self.assertIsInstance(self.call("admin", "GET", "/structure-check").json()["problems"], list)
        o = self.call("admin", "GET", "/org").json()["people"]
        clerk = next(x for x in o if x["email"] == "clerk1@navyacon.com")
        self.call("admin", "PUT", "/admin/users/" + clerk["id"], json={"phone": "9848012345", "version": clerk["updated_at"]})
        if clerk["updated_at"]:
            self.refused("admin", "PUT", "/admin/users/" + clerk["id"], "someone else", json={"phone": "9848012346", "version": "2000-01-01 00:00:00"})

    def test_25_issuing_office(self):
        offices = {o["code"]: o for o in self.call("admin", "GET", "/lookups").json()["offices"]}
        vz = offices["VSKP"]
        self.assertIn("Square Plaza", vz["address"]); self.assertEqual(vz["pincode"], "530045")
        base = {k: vz[k] for k in ("code", "name", "address", "city", "state", "pincode", "phone", "email")}
        self.refused("admin", "PUT", "/admin/offices/" + vz["id"], "another state", json=dict(base, gstin="36AADFN7300H1ZI"))
        self.refused("admin", "PUT", "/admin/offices/" + vz["id"], "6 digits", json=dict(base, gstin=vz["gstin"], pincode="5300"))
        self.call("admin", "PUT", "/admin/offices/" + vz["id"], json=dict(base, gstin=vz["gstin"]))
        i = self.approved_indent(items=[{"description": "ZZ office test", "unit": "no", "quantity": 5}])
        p = self.po("proc", i, qty=5, rate=100)
        self.assertEqual(self.call("proc", "GET", "/pos/" + p["id"]).json()["issuing_office"]["code"], "HYD")   # follows the site
        d = self.call("proc", "GET", "/pos/" + p["id"]).json()
        body = {"indent_id": i["id"], "vendor_id": d["vendor_id"], "delivery_date": d["delivery_date"], "remarks": "x", "quotation_declaration": "Rate contract", "office_id": vz["id"],
                "items": [{"indent_item_id": x["indent_item_id"], "description": x["description"], "unit": x["unit"], "quantity": x["quantity"], "rate": x["rate"], "gst_pct": x["gst_pct"]} for x in d["items"]]}
        self.call("proc", "PUT", "/pos/" + p["id"], json=body)
        p = self.call("proc", "POST", "/pos/%s/issue" % p["id"]).json()
        self.assertTrue(p["number"].startswith("NC-PO-VSKP"))
        self.assertEqual(p["issuing_office"]["gstin"][:2], "37")
        self.refused("proc", "PUT", "/pos/" + p["id"], json=dict(body, office_id=offices["HYD"]["id"]))
        self.assertEqual(self.call("proc", "GET", "/pdf/po/" + p["id"]).status_code, 200)

    def test_26_review_fixes(self):
        from app import pdfdocs
        self.assertEqual(pdfdocs.gst_kind({"gstin": "36AAA"}, {"gstin": "36BBB"}), "intra")
        self.assertEqual(pdfdocs.gst_kind({"gstin": "37AAA"}, {"gstin": "36BBB"}), "inter")
        self.assertEqual(pdfdocs.gst_kind({"gstin": "37AAA"}, {}), "unknown")
        # a reversed receipt no longer blocks an amendment
        i = self.approved_indent(items=[{"description": "ZZ review", "unit": "no", "quantity": 4}])
        p = self.call("proc", "POST", "/pos/%s/issue" % self.po("proc", i, qty=4, rate=100)["id"]).json()
        g = self.call("store1", "POST", "/receipts", json={"po_id": p["id"], "remarks": "x", "lines": [{"po_item_id": p["items"][0]["id"], "quantity": 4}]}).json()
        self.call("proc", "POST", "/receipts/%s/reverse" % g["id"], json={"remarks": "wrong PO"})
        self.assertEqual(self.call("proc", "POST", "/pos/%s/amend" % p["id"], json={"remarks": "rate change"}).json()["status"], "draft")
        # an approved, not yet issued PO can be cancelled by its raiser, with a reason
        i = self.approved_indent(items=[{"description": "TMT steel", "unit": "kg", "quantity": 3000}])
        p = self.call("proc", "POST", "/pos/%s/submit" % self.po("proc", i, qty=3000, rate=64)["id"]).json()
        self.call("md", "POST", "/pos/%s/approve" % p["id"], json={"remarks": "ok"})
        self.assertIn("cancel", self.call("proc", "GET", "/pos/" + p["id"]).json()["actions"])
        self.refused("proc", "POST", "/pos/%s/cancel" % p["id"], "why", json={"remarks": ""})
        self.assertEqual(self.call("proc", "POST", "/pos/%s/cancel" % p["id"], json={"remarks": "vendor withdrew"}).json()["status"], "cancelled")
        # someone with history cannot be deleted
        o = {x["email"]: x for x in self.call("admin", "GET", "/org").json()["people"]}
        self.refused("admin", "DELETE", "/admin/users/" + o["store1@navyacon.com"]["id"], "deactivate")
        # bad shapes are refused, not crashed on
        self.refused("site1", "POST", "/indents", "expected form", json={"site_id": self.site("GCB"), "items": "cement"})
        self.refused("site1", "POST", "/login", json={"email": -1, "password": []})

    def test_27_owner_decisions(self):
        # item-wise approval: the approver cuts a quantity and leaves a line out, each with a reason
        i = self.indent(items=[{"description": "ZZ cement", "unit": "bag", "quantity": 100}, {"description": "ZZ sand", "unit": "cum", "quantity": 10}, {"description": "ZZ bricks", "unit": "no", "quantity": 500}])
        d = self.call("pm", "GET", "/indents/" + i["id"]).json()
        c, sa, br = d["items"]
        path = "/indents/%s/approve" % i["id"]
        self.refused("pm", "POST", path, "why", json={"remarks": "ok", "lines": [{"id": c["id"], "quantity": 60}]})
        self.refused("pm", "POST", path, "does not belong", json={"remarks": "ok", "lines": [{"id": "zz-nope", "quantity": 1, "note": "x"}]})
        self.refused("pm", "POST", path, "more than zero", json={"remarks": "ok", "lines": [{"id": c["id"], "quantity": 0, "note": "x"}]})
        self.refused("pm", "POST", path, "every line", json={"remarks": "ok", "lines": [{"id": x["id"], "not_approved": True, "note": "no"} for x in d["items"]]})
        self.assertEqual(self.call("pm", "GET", "/indents/" + i["id"]).json()["status"], "pending_approval")
        r = self.call("pm", "POST", path, json={"remarks": "approved in part", "lines": [{"id": c["id"], "quantity": 60, "note": "site has stock"}, {"id": sa["id"], "not_approved": True, "note": "not needed yet"}]}).json()
        self.assertEqual(r["status"], "approved")
        got = {x["description"]: x for x in self.call("proc", "GET", "/indents/" + i["id"]).json()["items"]}
        self.assertEqual((got["ZZ cement"]["quantity"], got["ZZ cement"]["asked_quantity"], got["ZZ cement"]["line_note"]), (60, 100, "site has stock"))
        self.assertEqual((got["ZZ sand"]["quantity"], got["ZZ sand"]["asked_quantity"]), (0, 10))
        self.assertEqual((got["ZZ bricks"]["quantity"], got["ZZ bricks"]["asked_quantity"]), (500, None))
        self.assertEqual(got["ZZ cement"]["open_to_order"], 60); self.assertEqual(got["ZZ sand"]["open_to_order"], 0)
        tl = " ".join(str(t.get("remarks")) for t in self.call("proc", "GET", "/indents/" + i["id"]).json()["timeline"])
        self.assertIn("ZZ cement 100 to 60", tl); self.assertIn("ZZ sand not approved", tl)
        # the raiser was told what changed
        notes = " ".join(n["text"] for n in self.call("site1", "GET", "/notifications").json())
        self.assertIn("approved in part", notes)
        # approving without any lines still approves everything as asked
        j = self.indent()
        self.call("pm", "POST", "/indents/%s/approve" % j["id"], json={"remarks": "ok"})
        self.assertEqual([x["asked_quantity"] for x in self.call("proc", "GET", "/indents/" + j["id"]).json()["items"]], [None, None])

        # the manager can cancel an approved indent that has nothing against it; nobody else
        k = self.approved_indent()
        self.assertIn("cancel", self.call("pm", "GET", "/indents/" + k["id"]).json()["actions"])
        for who in ("site1", "proc", "store1"):
            self.assertNotIn("cancel", self.call(who, "GET", "/indents/" + k["id"]).json()["actions"])
            self.refused(who, "POST", "/indents/%s/cancel" % k["id"], json={"remarks": "x"})
        self.refused("pm", "POST", "/indents/%s/cancel" % k["id"], "remarks", json={"remarks": ""})
        self.assertEqual(self.call("pm", "POST", "/indents/%s/cancel" % k["id"], json={"remarks": "no longer needed"}).json()["status"], "cancelled")
        self.assertIn("cancelled", " ".join(n["text"] for n in self.call("site1", "GET", "/notifications").json()))
        self.refused("pm", "POST", "/indents/%s/cancel" % k["id"], "approved")
        self.assertNotIn(k["id"], [x["id"] for x in self.call("proc", "GET", "/indents").json() if x["status"] != "cancelled"])
        # ... but not once an order exists
        m = self.approved_indent(items=[{"description": "ZZ cancel", "unit": "no", "quantity": 2}])
        self.po("proc", m, qty=2, rate=10)
        self.assertNotIn("cancel", self.call("pm", "GET", "/indents/" + m["id"]).json()["actions"])
        self.refused("pm", "POST", "/indents/%s/cancel" % m["id"], "order", json={"remarks": "x"})

        # the MD can return a PO for correction, with a reason; it goes back to its raiser as a draft
        o = self.approved_indent(items=[{"description": "ZZ steel", "unit": "kg", "quantity": 5000}])
        p = self.call("proc", "POST", "/pos/%s/submit" % self.po("proc", o, qty=5000, rate=70)["id"]).json()
        acts = self.call("md", "GET", "/pos/" + p["id"]).json()["actions"]
        self.assertTrue({"approve", "return", "reject"} <= set(acts), acts)
        self.refused("md", "POST", "/pos/%s/return" % p["id"], "remarks", json={"remarks": ""})
        self.refused("proc", "POST", "/pos/%s/return" % p["id"], json={"remarks": "x"})
        r = self.call("md", "POST", "/pos/%s/return" % p["id"], json={"remarks": "rate is high, ask the vendor again"}).json()
        self.assertEqual(r["status"], "draft")
        self.assertIn("returned for correction", " ".join(n["text"] for n in self.call("proc", "GET", "/notifications").json()))

        # the PM sees PO values on the orders for their sites
        g = self.approved_indent(items=[{"description": "ZZ values", "unit": "no", "quantity": 3}])
        q = self.call("proc", "POST", "/pos/%s/submit" % self.po("proc", g, qty=3, rate=200)["id"]).json()
        seen = self.call("pm", "GET", "/pos/" + q["id"]).json()
        self.assertIsNotNone(seen["total"]); self.assertIsNotNone(seen["items"][0]["rate"])
        self.assertTrue(all(x["total"] is not None for x in self.call("pm", "GET", "/pos").json()))
        # ... while site staff still do not
        self.assertIsNone(self.call("site1", "GET", "/pos/" + q["id"]).json()["total"]) if self.call("site1", "GET", "/pos/" + q["id"], ok=False).status_code == 200 else None

    def test_28_po_print_details(self):
        i = self.approved_indent(items=[{"description": "ZZ wire", "unit": "kg", "quantity": 8}])
        line = i["items"][0]["id"]
        p = self.call("proc", "POST", "/pos", json={"indent_id": i["id"], "vendor_id": self.vendor(), "delivery_date": soon(), "remarks": "INTERNAL-NOTE-ZZ", "quotation_declaration": "Rate contract",
                      "items": [{"indent_item_id": line, "description": "GI binding wire 18 SWG", "unit": "kg", "quantity": 8, "rate": 90, "gst_pct": 18}]}).json()
        p = self.call("proc", "POST", "/pos/%s/issue" % p["id"]).json()
        self.assertEqual((p["items"][0]["description"], p["items"][0]["indent_description"]), ("GI binding wire 18 SWG", "ZZ wire"))
        self.assertTrue(any("GSTIN" in x for x in p["bill_to"]["lines"]))
        self.assertTrue(any("GSTIN" in x for x in p["ship_to"]["lines"]))
        from pypdf import PdfReader
        for who in ("proc", "site1"):
            r = self.call(who, "GET", "/pdf/po/" + p["id"])
            text = " ".join(pg.extract_text() for pg in PdfReader(io.BytesIO(r.content)).pages)
            for want in ("BILL TO", "SHIP TO", "GSTIN", "GI binding wire"):
                self.assertIn(want, text, who)
            for gone in ("Prepared by", "Managing Director", "Procurement Manager"):   # no signature boxes on a PO
                self.assertNotIn(gone, text, who)
            self.assertNotIn("INTERNAL-NOTE-ZZ", text)

    def test_29_flowchart_local_purchase(self):
        boss = next(p for p in self.call("admin", "GET", "/org").json()["people"] if p["email"] == "proc@navyacon.com")
        self.call("admin", "PUT", "/admin/roles/local_purchases", json={"name": "Local Purchases", "permissions": ["local.buy"], "default_po_limit": 0})
        self.call("admin", "POST", "/admin/users", json={"name": "ZZ Local Buyer", "email": "zz.local@navyacon.com", "password": PASSWORD, "role_key": "local_purchases", "reports_to": boss["id"], "site_ids": [self.site("GCB")]})
        conn = db.connect()
        with db.tx(conn):
            conn.execute("UPDATE members SET must_change_password=0 WHERE email='zz.local@navyacon.com'")
        conn.close()
        buyer = next(b for b in self.call("proc", "GET", "/lookups").json()["buyers"] if b["name"] == "ZZ Local Buyer")
        self.assertTrue(buyer["local"])
        i = self.approved_indent(items=[{"description": "ZZ nails", "unit": "kg", "quantity": 5}])
        self.assertNotIn("dispatch", self.call("zz.local", "GET", "/indents/" + i["id"], ok=False).json().get("actions", []))
        self.call("proc", "POST", "/indents/%s/assign" % i["id"], json={"buyer_id": buyer["id"]})
        seen = self.call("zz.local", "GET", "/indents/" + i["id"]).json()
        self.assertEqual(seen["actions"], ["dispatch"])
        self.call("zz.local", "POST", "/indents/%s/dispatch" % i["id"], json={"source": "ZZ Hardware", "expected_date": soon(1), "remarks": "bought", "lines": [{"item_id": seen["items"][0]["id"], "quantity": 5}]})
        self.call("store1", "POST", "/receipts", json={"indent_id": i["id"], "remarks": "received", "lines": [{"item_id": seen["items"][0]["id"], "quantity": 5}]})
        self.assertEqual(self.call("proc", "GET", "/indents/" + i["id"]).json()["status"], "completed")

    def test_23_ticket_and_retry(self):
        self.assertEqual(self.c.get("/api/lookups?token=" + self.as_("md")["Authorization"][7:]).status_code, 403)
        i = self.indent(items=[{"description": "ZZ ticket", "unit": "no", "quantity": 1}])
        path = "/api/pdf/indent/" + i["id"]
        t = self.call("site1", "POST", "/ticket", json={"path": path}).json()["ticket"]
        self.assertEqual(self.c.get(path + "?ticket=" + t).status_code, 200)
        self.assertEqual(self.c.get(path + "?ticket=" + t).status_code, 403)            # single use
        body = {"site_id": self.site("GCB"), "required_date": soon(), "items": [{"description": "ZZ retry", "unit": "no", "quantity": 1}], "submit": True}
        h = dict(self.as_("site1"), **{"Idempotency-Key": "zz-1"})
        a = self.c.post("/api/indents", headers=h, json=body).json()
        b = self.c.post("/api/indents", headers=h, json=body).json()
        self.assertEqual(a["id"], b["id"])

    # -- 30. amounts on an indent bought without a PO
    def bill_file(self, who):
        return self.call(who, "POST", "/documents", files={"file": ("bill.pdf", b"%PDF-1.4 bill", "application/pdf")}, data={"category": "bill"}).json()["id"]

    def a_bill(self, who, amount=4500, no="B-1", shop="ZZ Hardware"):
        return {"amount": amount, "bill_no": no, "vendor_name": shop, "document_id": self.bill_file(who)}

    def test_30_indent_bills_without_po(self):
        i = self.approved_indent()
        lines = [{"item_id": i["items"][0]["id"], "quantity": 5}]
        send = {"lines": lines, "remarks": "bought", "source": "ZZ Hardware", "expected_date": soon(1)}
        self.assertNotIn("add_bill", i["actions"])   # nothing sent yet
        self.refused("proc", "POST", "/indents/%s/add-bill" % i["id"], json=self.a_bill("proc"))
        month = lambda: self.call("md", "GET", "/dashboard").json()["more"]["local_value_month"]
        before = month()
        # a bad bill stops the whole dispatch
        self.refused("proc", "POST", "/indents/%s/dispatch" % i["id"], "attach", json={**send, "bill": {"amount": 10}})
        self.assertEqual(self.call("proc", "GET", "/indents/" + i["id"]).json()["items"][0]["dispatched"], 0)
        d = self.call("proc", "POST", "/indents/%s/dispatch" % i["id"], json={**send, "bill": self.a_bill("proc")}).json()
        self.assertEqual((d["amount"], d["bill_value"], len(d["bills"])), (4500, 4500, 1))
        self.assertIn("add_bill", d["actions"])
        self.assertEqual(month(), before + 4500)
        self.assertEqual(next(x for x in self.call("md", "GET", "/indents").json() if x["id"] == i["id"])["amount"], 4500)
        # the same shop's bill number is counted once, here and as a local purchase
        self.refused("proc", "POST", "/indents/%s/add-bill" % i["id"], "already", json=self.a_bill("proc"))
        self.refused("store1", "POST", "/local", "already", json={"site_id": self.site("GCB"), "vendor_name": "zz hardware", "bill_no": "b-1",
                     "bill_date": soon(0), "bill_total": 4500, "items": [], "document_ids": [self.bill_file("store1")]})
        # someone without rates sees neither the amount nor the file
        seen = self.call("site1", "GET", "/indents/" + i["id"]).json()
        self.assertEqual((seen["amount"], seen["bills"][0]["amount"], seen["bills"][0]["file"], seen["documents"]), (None, None, None, []))
        doc = d["bills"][0]["file"]["id"]
        self.assertEqual(self.call("site1", "GET", "/documents/%s/file" % doc, ok=False).status_code, 403)
        self.refused("proc", "DELETE", "/documents/" + doc, "recorded bill")
        d = self.call("proc", "POST", "/indents/%s/remove-bill" % i["id"], json={"bill_id": d["bills"][0]["id"]}).json()
        self.assertEqual((d["amount"], d["bills"], month()), (None, [], before))

    # -- 31. a completed indent that was closed short because it was bought as a local purchase
    def test_31_value_on_a_completed_indent_bought_as_local_purchase(self):
        i = self.approved_indent()
        self.call("proc", "POST", "/indents/%s/assign" % i["id"], json={"buyer_id": self.call("proc", "GET", "/me").json().get("id")}, ok=False)
        d = self.call("proc", "POST", "/indents/%s/close-short" % i["id"], json={"remarks": "bought locally"}, ok=False)
        if d.status_code != 200:   # close short needs the indent in procurement first
            self.call("proc", "POST", "/indents/%s/dispatch" % i["id"], json={"lines": [{"item_id": i["items"][0]["id"], "quantity": 1}], "remarks": "x", "source": "Store", "expected_date": soon(1)})
            self.call("proc", "POST", "/indents/%s/close-short" % i["id"], json={"remarks": "bought locally"})
        lp = self.call("store1", "POST", "/local", json={"site_id": self.site("GCB"), "vendor_name": "ZZ Traders", "bill_no": "T-9", "bill_date": soon(0),
                                                         "bill_total": 900, "items": [], "document_ids": [self.bill_file("store1")]}).json()
        month = lambda: self.call("md", "GET", "/dashboard").json()["more"]["local_value_month"]
        before = month()
        seen = self.call("proc", "GET", "/indents/" + i["id"]).json()
        self.assertEqual(seen["status"], "completed")
        self.assertIn("add_bill", seen["actions"])
        self.assertIn(lp["id"], [x["id"] for x in seen["local_choices"]])
        self.refused("proc", "POST", "/indents/%s/add-bill" % i["id"], "choose it", json=self.a_bill("proc", 900, "T-9", "ZZ Traders"))
        d = self.call("proc", "POST", "/indents/%s/add-bill" % i["id"], json={"lp_id": lp["id"]}).json()
        self.assertEqual((d["amount"], d["bills"][0]["lp_number"], month()), (900, lp["number"], before))   # not counted twice
        row = next(x for x in self.call("proc", "GET", "/without-po").json() if x["id"] == i["id"])
        self.assertEqual((row["bills"], row["bill_amount"]), (1, 900))
        self.refused("proc", "POST", "/indents/%s/add-bill" % i["id"], "not available", json={"lp_id": lp["id"]})
        self.call("pm", "POST", "/local/%s/reject" % lp["id"], json={"remarks": "no"})
        self.assertIsNone(self.call("proc", "GET", "/indents/" + i["id"]).json()["amount"])


    # -- one purchase order for several indents
    def combined(self, a, b, qa=10, qb=5, rate=100, who="proc", ok=True):
        body = {"indent_id": a["id"], "indent_ids": [a["id"], b["id"]], "vendor_id": self.vendor(), "delivery_date": soon(5), "remarks": "Combined",
                "quotation_declaration": "Rate contract",
                "items": [{"indent_item_id": x["items"][0]["id"], "quantity": q, "rate": rate, "gst_pct": 18} for x, q in ((a, qa), (b, qb)) if q]}
        return self.call(who, "POST", "/pos", json=body, ok=ok)

    def test_32_one_po_for_two_indents(self):
        a = self.approved_indent(items=[{"description": "ZZ Cement", "unit": "bag", "quantity": 10}])
        b = self.approved_indent(items=[{"description": "ZZ Bricks", "unit": "no", "quantity": 5}])
        p = self.combined(a, b).json()
        self.assertEqual([x["number"] for x in p["indents"]], [a["number"], b["number"]])
        self.assertEqual([x["indent_number"] for x in p["items"]], [a["number"], b["number"]])
        self.assertEqual(p["value_for_limit"], 1770.0)
        # both indents show the draft order, and neither can be cancelled under it
        for x in (a, b):
            seen = self.call("proc", "GET", "/indents/" + x["id"]).json()
            self.assertEqual([o["id"] for o in seen["pos"]], [p["id"]])
            self.assertEqual(seen["stage"], "po_draft")
        self.refused("pm", "POST", "/indents/%s/cancel" % b["id"], json={"remarks": "no"})
        p = self.call("proc", "POST", "/pos/%s/issue" % p["id"]).json()
        for x, value in ((a, 1180.0), (b, 590.0)):       # each indent is charged for its own lines only
            seen = self.call("proc", "GET", "/indents/" + x["id"]).json()
            self.assertEqual((seen["status"], seen["po_value"], seen["items"][0]["ordered"]), ("in_procurement", value, seen["items"][0]["quantity"]))
        g = self.call("store1", "POST", "/receipts", json={"po_id": p["id"], "remarks": "all in", "lines": [{"po_item_id": x["id"], "quantity": x["quantity"]} for x in p["items"]]}).json()
        for x in (a, b):
            seen = self.call("proc", "GET", "/indents/" + x["id"]).json()
            self.assertEqual(seen["status"], "completed", x["number"])
            self.assertEqual([r["id"] for r in seen["grns"]], [g["id"]])
        # reversing the receipt reopens both
        self.call("proc", "POST", "/receipts/%s/reverse" % g["id"], json={"remarks": "wrong entry"})
        for x in (a, b):
            self.assertEqual(self.call("proc", "GET", "/indents/" + x["id"]).json()["status"], "in_procurement")

    def test_33_combined_po_rules(self):
        a = self.approved_indent(items=[{"description": "ZZ Paint", "unit": "ltr", "quantity": 10}])
        b = self.approved_indent(items=[{"description": "ZZ Putty", "unit": "kg", "quantity": 50}])
        far = self.approved_indent(who="site2", site="KPH", items=[{"description": "ZZ Wire", "unit": "m", "quantity": 5}])
        self.assertIn("same site", self.combined(a, far, ok=False).json()["detail"])
        waiting = self.indent(items=[{"description": "ZZ Nails", "unit": "kg", "quantity": 5}])
        self.assertIn("approved indent", self.combined(a, waiting, ok=False).json()["detail"])
        # an indent with no line ticked is left off the order
        p = self.combined(a, b, qb=0).json()
        self.assertEqual([x["id"] for x in p["indents"]], [a["id"]])
        # it can be added to the saved draft later
        body = {"indent_id": a["id"], "indent_ids": [a["id"], b["id"]], "vendor_id": self.vendor(), "delivery_date": soon(5), "remarks": "Combined", "quotation_declaration": "x",
                "items": [{"indent_item_id": x["items"][0]["id"], "quantity": 5, "rate": 100} for x in (a, b)]}
        p = self.call("proc", "PUT", "/pos/" + p["id"], json=body).json()
        self.assertEqual(len(p["indents"]), 2)
        # the limit counts every live order on either indent
        self.call("proc", "POST", "/pos/%s/issue" % p["id"])
        single = self.po("proc", b, qty=1, rate=100)
        self.assertEqual(single["value_for_limit"], round(118 + p["total"], 2))

    # -- sending the order to the vendor
    def test_34_send_po_to_vendor(self):
        i = self.approved_indent(items=[{"description": "ZZ Glass", "unit": "no", "quantity": 5}])
        p = self.po("proc", i, qty=5, rate=100)
        url = "/pos/%s/sent" % p["id"]
        self.refused("proc", "POST", url, "issued", json={"channel": "email", "to": "a@b.in"})
        self.call("proc", "POST", "/pos/%s/issue" % p["id"])
        self.refused("proc", "POST", url, "email", json={"channel": "email", "to": "nobody"})
        self.refused("proc", "POST", url, "mobile", json={"channel": "whatsapp", "to": "12345"})
        self.refused("proc", "POST", url, json={"channel": "pigeon", "to": "a@b.in"})
        self.refused("store1", "POST", url, json={"channel": "email", "to": "a@b.in"})
        self.call("proc", "POST", url, json={"channel": "email", "to": "vendor@example.com"})
        d = self.call("proc", "POST", url, json={"channel": "whatsapp", "to": "98480 00000"}).json()
        said = [(t["action"], t["remarks"]) for t in d["timeline"]]
        self.assertIn(("Opened email to send to the vendor", "To vendor@example.com"), said)
        self.assertIn(("Opened WhatsApp to send to the vendor", "To 9848000000"), said)

    def test_35_email_po_with_pdf(self):
        i = self.approved_indent(items=[{"description": "ZZ Door", "unit": "no", "quantity": 5}])
        p = self.po("proc", i, qty=5, rate=100)
        self.call("proc", "POST", "/pos/%s/issue" % p["id"])
        url, send = "/pos/%s/email" % p["id"], {"to": "vendor@example.com", "message": "Please supply"}
        off = {"MIS_SMTP_USER": "", "MIS_SMTP_PASSWORD": ""}
        with mock.patch.dict(os.environ, off):
            self.assertFalse(self.call("proc", "GET", "/pos/" + p["id"]).json()["email_ready"])
            self.refused("proc", "POST", url, "not set up", json=send)
        on = {"MIS_SMTP_USER": "po@example.com", "MIS_SMTP_PASSWORD": "abcd efgh"}
        with mock.patch.dict(os.environ, on), mock.patch("app.mailer.smtplib.SMTP_SSL") as smtp:
            server = smtp.return_value.__enter__.return_value
            self.refused("proc", "POST", url, "valid email", json={**send, "to": "a@b.in, c@d.in"})
            self.refused("store1", "POST", url, json=send)
            server.send_message.assert_not_called()
            d = self.call("proc", "POST", url, json=send).json()
            self.assertTrue(d["email_ready"])
            server.login.assert_called_with("po@example.com", "abcdefgh")
            sent = server.send_message.call_args[0][0]
            self.assertEqual(sent["To"], "vendor@example.com")
            pdf = next(sent.iter_attachments())
            self.assertTrue(pdf.get_content().startswith(b"%PDF"))
            self.assertIn(("Emailed to the vendor with the PDF", "To vendor@example.com"), [(t["action"], t["remarks"]) for t in d["timeline"]])
            # a failed send is reported and not written to the history
            server.send_message.side_effect = OSError("down")
            self.refused("proc", "POST", url, "could not be sent", json=send)
            after = self.call("proc", "GET", "/pos/" + p["id"]).json()
            self.assertEqual(len(after["timeline"]), len(d["timeline"]))


if __name__ == "__main__":
    unittest.main()
