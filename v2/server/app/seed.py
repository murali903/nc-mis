"""First-run data: the company, offices, sites, roles, the test logins from the
onboarding note, a few vendors and (optionally) a handful of demo records that
were created by running the real actions, so every number and timeline is genuine.

    python -m app.seed            # reset the local database and load everything
    python -m app.seed --bare     # structure and people only, no demo records

The shared test password comes from MIS_SEED_PASSWORD (default: the one in the
onboarding email). It is only for the local database."""
from __future__ import annotations

import datetime as dt
import json
import os
import secrets
import sys

from . import admin, core, db, indents, pos, receipts, storage
from .domain import model as m

PERM = {
    "site_engineer": [m.INDENT_CREATE],
    "storekeeper": [m.INDENT_CREATE, m.RECEIPT_RECORD],
    "project_manager": [m.INDENT_CREATE, m.INDENT_APPROVE],
    "procurement_clerk": [m.PO_CREATE, m.PO_VIEW_COMPANY, m.INDENT_VIEW_COMPANY],
    "procurement_manager": [m.PO_CREATE, m.PO_APPROVE, m.PO_CLOSE, m.PO_VIEW_COMPANY, m.INDENT_VIEW_COMPANY, m.VENDOR_MANAGE],
    "general_manager": [m.INDENT_APPROVE, m.PO_APPROVE, m.PO_VIEW_COMPANY, m.INDENT_VIEW_COMPANY],
    "md": [m.INDENT_APPROVE, m.PO_APPROVE, m.PO_VIEW_COMPANY, m.INDENT_VIEW_COMPANY],
    "admin": [m.ADMIN, m.PO_CLOSE, m.VENDOR_MANAGE, m.PO_VIEW_COMPANY, m.INDENT_VIEW_COMPANY],
}
ROLES = [  # key, name, default PO limit (None = no ceiling)
    ("site_engineer", "Site Engineer", 0), ("storekeeper", "Storekeeper", 0), ("project_manager", "Project Manager", 0),
    ("procurement_clerk", "Procurement Clerk", 0), ("procurement_manager", "Procurement Manager", 50000),
    ("general_manager", "General Manager", 500000), ("md", "Managing Director", None), ("admin", "Administrator", 0),
]
USERS = [  # email, name, role, reports to, sites
    ("md@navyacon.com", "Managing Director", "md", None, []),
    ("admin@navyacon.com", "System Admin", "admin", "md@navyacon.com", []),
    ("pm@navyacon.com", "Project Manager", "project_manager", "md@navyacon.com", ["GCB", "KPH", "VZG"]),
    ("proc@navyacon.com", "Procurement Manager", "procurement_manager", "md@navyacon.com", []),
    ("clerk1@navyacon.com", "Procurement Clerk", "procurement_clerk", "proc@navyacon.com", []),
    ("site1@navyacon.com", "Site Engineer 1", "site_engineer", "pm@navyacon.com", ["GCB"]),
    ("site2@navyacon.com", "Site Engineer 2", "site_engineer", "pm@navyacon.com", ["KPH", "VZG"]),
    ("store1@navyacon.com", "Storekeeper", "storekeeper", "pm@navyacon.com", ["GCB", "KPH"]),
]
VENDORS = [
    ("Sri Lakshmi Cement Traders", "36AAGFS1234K1Z5", "R. Prasad", "9848000101", "cement"),
    ("Godavari Steel Corporation", "36AABCG5678M1Z2", "K. Raju", "9848000102", "steel"),
    ("Deccan Aggregates and Sand", "36AAECD9012N1ZB", "S. Imran", "9848000103", "sand, aggregates"),
    ("Venkat Electricals", "36AAHFV3456P1Z8", "V. Rao", "9848000104", "electrical"),
]


def reset(path=None) -> None:
    if db.USE_PG:
        db.pg_reset()
        return
    p = db.Path(path) if path else db.DB_PATH
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(str(p) + suffix)
        except OSError:
            pass


# Office addresses as printed on the company letterhead.
OFFICE_ADDRESSES = {
    "HYD": ("Unit 332, Kokapet Terminal\nGandipet - Kokapet Road", "Hyderabad", "Telangana", "500075"),
    "VSKP": ("5th Floor, Square Plaza\nMadhurawada", "Visakhapatnam", "Andhra Pradesh", "530045"),
    "BBSR": ("Plot 178/1004\nMillennium City, Pahala", "Khordha", "Odisha", "754001"),
}


def fill_office_addresses(conn) -> None:
    """Fills in an office's address from the letterhead only where none has been entered, so an admin's edits are never overwritten."""
    for code, (addr, city, state, pin) in OFFICE_ADDRESSES.items():
        conn.execute("UPDATE offices SET address=?, city=COALESCE(NULLIF(city,''),?), state=COALESCE(NULLIF(state,''),?), pincode=COALESCE(NULLIF(pincode,''),?) "
                     "WHERE code=? AND (address IS NULL OR address='')", (addr, city, state, pin, code))
    conn.execute("UPDATE offices SET phone='+91 70327 03355' WHERE phone IS NULL OR phone=''")
    conn.execute("UPDATE companies SET phone='+91 70327 03355' WHERE phone IS NULL OR phone='' OR phone='040 2355 0000'")
    # The placeholder street address from the first set-up is not ours: addresses are kept per office.
    conn.execute("UPDATE companies SET address=NULL WHERE address LIKE 'Plot 21, Road No. 3, Banjara Hills%'")
    conn.execute("UPDATE offices SET email='info@navyacon.com' WHERE email IS NULL OR email=''")


def structure(conn, password: str) -> str:
    """Company, offices, sites, roles, people, settings, vendors. Returns the company id."""
    cid = db.new_id()
    conn.execute("INSERT INTO companies(id, code, name, legal_name, gstin, pan, address, phone, email) VALUES (?,?,?,?,?,?,?,?,?)",
                 (cid, "NC", "Navya Constructions", "Navya Constructions (a partnership firm)", "36AADFN7300H1ZI", "AADFN7300H",
                  None, "+91 70327 03355", "info@navyacon.com"))
    offices = {}
    for code, name, city, state, gstin in (("HYD", "Hyderabad", "Hyderabad", "Telangana", "36AADFN7300H1ZI"),
                                           ("VSKP", "Visakhapatnam", "Visakhapatnam", "Andhra Pradesh", "37AADFN7300H1ZG"),
                                           ("BBSR", "Bhubaneswar", "Bhubaneswar", "Odisha", "21AADFN7300H1ZT")):
        oid = db.new_id()
        offices[code] = oid
        conn.execute("INSERT INTO offices(id, company_id, code, name, city, state, gstin) VALUES (?,?,?,?,?,?,?)", (oid, cid, code, name, city, state, gstin))
    fill_office_addresses(conn)
    sites = {}
    for code, name, loc, office, budget in (("GCB", "Gachibowli Commercial Block", "Gachibowli, Hyderabad", "HYD", 2500000),
                                            ("KPH", "Kokapet Housing Phase 2", "Kokapet, Hyderabad", "HYD", 1800000),
                                            ("VZG", "Vizag Port Road Residences", "Port Road, Visakhapatnam", "VSKP", 1200000)):
        sid = db.new_id()
        sites[code] = sid
        conn.execute("INSERT INTO sites(id, company_id, office_id, code, name, location, budget) VALUES (?,?,?,?,?,?,?)", (sid, cid, offices[office], code, name, loc, budget))
    for key, name, limit in ROLES:
        conn.execute("INSERT INTO roles(id, company_id, key, name, permissions, default_po_limit, unlimited) VALUES (?,?,?,?,?,?,?)",
                     (db.new_id(), cid, key, name, json.dumps(sorted(PERM[key])), limit or 0, 1 if limit is None else 0))
    ids = {}
    for email, name, role, _, site_codes in USERS:
        r = next(x for x in ROLES if x[0] == role)
        mid = db.new_id()
        ids[email] = mid
        conn.execute("INSERT INTO members(id, company_id, name, email, password_hash, role_key, po_limit, po_unlimited) VALUES (?,?,?,?,?,?,?,?)",
                     (mid, cid, name, email, core.hash_password(password), role, r[2] or 0, 1 if r[2] is None else 0))
        for sc in site_codes:
            conn.execute("INSERT INTO member_sites(member_id, site_id) VALUES (?,?)", (mid, sites[sc]))
    for email, _, _, boss, _ in USERS:
        if boss:
            conn.execute("UPDATE members SET reports_to=? WHERE id=?", (ids[boss], ids[email]))
    conn.execute("INSERT INTO settings(company_id, key, value) VALUES (?,?,?)", (cid, "local_purchase_limit", "10000"))
    conn.execute("INSERT INTO settings(company_id, key, value) VALUES (?,?,?)", (cid, "default_gst", "18"))
    for name, gstin, contact, phone, cat in VENDORS:
        conn.execute("INSERT INTO vendors(id, company_id, name, gstin, contact, phone, category) VALUES (?,?,?,?,?,?,?)", (db.new_id(), cid, name, gstin, contact, phone, cat))
    return cid


def _ctx(conn, email):
    r = db.row(conn, "SELECT id FROM members WHERE email=?", (email,))
    return core.make_ctx(conn, r["id"])


def demo(conn) -> None:
    """Records made by driving the real use-cases, one transaction per action."""
    soon = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()
    site = lambda code: db.row(conn, "SELECT id FROM sites WHERE code=?", (code,))["id"]
    vend = lambda frag: db.row(conn, "SELECT id FROM vendors WHERE name LIKE ?", ("%" + frag + "%",))["id"]

    def do(email, fn):
        with db.tx(conn):
            return fn(_ctx(conn, email))

    # 1. a full journey: raised, approved, bought directly, partly received
    i1 = do("site1@navyacon.com", lambda c: indents.save_draft(c, {"site_id": site("GCB"), "required_date": soon(10), "priority": "urgent", "purpose": "Slab casting, level 3",
            "items": [{"description": "OPC 53 grade cement", "unit": "bag", "quantity": 400}, {"description": "TMT bar Fe500D 12 mm", "unit": "kg", "quantity": 2500},
                      {"description": "River sand", "unit": "cum", "quantity": 20}]}))
    do("site1@navyacon.com", lambda c: indents.submit(c, i1["id"]))
    do("pm@navyacon.com", lambda c: indents.approve(c, i1["id"], "Approved for the level 3 slab"))
    its = {x["description"]: x["id"] for x in indents.items(conn, i1["id"])}
    p1 = do("proc@navyacon.com", lambda c: pos.save_draft(c, {"indent_id": i1["id"], "vendor_id": vend("Cement"), "delivery_date": soon(5), "remarks": "Deliver to site gate 2",
            "quotation_declaration": "Rate contract with the vendor, no fresh quotation taken", "terms": {"payment": "30 days from receipt", "delivery": "Within 5 days"},
            "items": [{"indent_item_id": its["OPC 53 grade cement"], "quantity": 100, "rate": 360, "gst_pct": 18}]}))
    do("proc@navyacon.com", lambda c: pos.issue(c, p1["id"]))
    p1i = pos.items(conn, p1["id"])[0]
    do("store1@navyacon.com", lambda c: receipts.receive(c, {"po_id": p1["id"], "remarks": "Truck delivered 60 bags, stacked in store 2",
            "lines": [{"po_item_id": p1i["id"], "quantity": 60}]}))

    # 2. steel above the procurement manager's limit goes to the MD
    p2 = do("clerk1@navyacon.com", lambda c: pos.save_draft(c, {"indent_id": i1["id"], "vendor_id": vend("Steel"), "delivery_date": soon(7), "remarks": "Fe500D, mill test certificates with each lot",
            "quotation_declaration": "Quoted by phone, written quote to follow", "items": [{"indent_item_id": its["TMT bar Fe500D 12 mm"], "quantity": 2500, "rate": 64, "gst_pct": 18}]}))
    do("clerk1@navyacon.com", lambda c: pos.submit(c, p2["id"]))

    # 3. waiting on the project manager
    i2 = do("site2@navyacon.com", lambda c: indents.save_draft(c, {"site_id": site("KPH"), "required_date": soon(14), "purpose": "Electrical conduit, block C",
            "items": [{"description": "PVC conduit 25 mm", "unit": "m", "quantity": 600}, {"description": "Modular switch 6A", "unit": "nos", "quantity": 120}]}))
    do("site2@navyacon.com", lambda c: indents.submit(c, i2["id"]))

    # 4. an indent returned for revision, and a draft
    i3 = do("site1@navyacon.com", lambda c: indents.save_draft(c, {"site_id": site("GCB"), "required_date": soon(6), "items": [{"description": "Shuttering plywood 12 mm", "unit": "sheet", "quantity": 80}]}))
    do("site1@navyacon.com", lambda c: indents.submit(c, i3["id"]))
    do("pm@navyacon.com", lambda c: indents.send_back(c, i3["id"], "Give the size of the sheet and the number of reuses", False))
    do("site1@navyacon.com", lambda c: indents.save_draft(c, {"site_id": site("GCB"), "required_date": soon(20), "purpose": "Curing compound",
            "items": [{"description": "Curing compound", "unit": "ltr", "quantity": 200}]}))

    # 5. a local purchase waiting on the project manager
    with db.tx(conn):
        c = _ctx(conn, "store1@navyacon.com")
        conn.execute("INSERT INTO documents(id, company_id, category, filename, stored_name, mime, size, uploaded_by) VALUES ('demobill01',?, 'bill','bill-demo.txt','demobill01.txt','text/plain',27,?)", (c.company_id, c.id))
        storage.put("demobill01.txt", b"Demo bill: binding wire, 20 kg\n", "text/plain")
        receipts.record_local(c, {"site_id": site("GCB"), "vendor_name": "Balaji Hardware, Gachibowli", "bill_no": "BH/2231", "bill_date": dt.date.today().isoformat(),
                                  "reason": "Binding wire ran out mid-pour", "document_ids": ["demobill01"],
                                  "items": [{"description": "Binding wire 18 gauge", "unit": "kg", "quantity": 20, "amount": 1600}]})


def main(argv=None) -> None:
    argv = argv if argv is not None else sys.argv[1:]
    # No password is kept in the code: use MIS_SEED_PASSWORD, or one is made up and shown once.
    password = os.environ.get("MIS_SEED_PASSWORD") or secrets.token_urlsafe(9)
    generated = not os.environ.get("MIS_SEED_PASSWORD")
    reset()
    conn = db.connect()
    db.init(conn)
    with db.tx(conn):
        structure(conn, password)
    if "--bare" not in argv:
        demo(conn)
    conn.close()
    if generated:
        print("Password for every seeded login (shown once):", password)
    print("Database ready at", "Postgres schema " + db.PG_SCHEMA if db.USE_PG else db.DB_PATH)


if __name__ == "__main__":
    main()
