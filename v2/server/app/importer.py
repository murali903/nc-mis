"""Loads a company's own vendors, site and people into the app, using the same checks as the Admin screens.

    python -m app.importer --vendors list.xlsx --people people.json            # trial run: nothing is saved
    python -m app.importer --vendors list.xlsx --people people.json --apply    # save

It only adds. A vendor, person, site or role that is already there is left as it is and reported.
Keep the two files outside the repository: they hold personal and business details.
New people must change their password at first sign-in. With --logins logins.csv each gets their own random temporary
password, listed in that new file (keep it private and delete it once handed out); otherwise all get MIS_IMPORT_PASSWORD.
Bank details and PAN in a vendor sheet are not read."""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import secrets
import sys

from . import admin, core, db

VENDOR_COLUMNS = {"name": "vendor / company name", "category": "material / service", "gstin": "gstin",
                  "address": "address", "phone": "phone", "email": "email"}


class _TrialRun(Exception):
    pass


def read_vendors(path: str) -> list[dict]:
    """Rows under the first line that has a vendor name heading; columns are found by their headings."""
    import openpyxl
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows = list(book.active.iter_rows(values_only=True))
    book.close()
    for n, row in enumerate(rows):
        heads = [str(c or "").strip().lower() for c in row]
        if any(h.startswith(VENDOR_COLUMNS["name"]) for h in heads):
            break
    else:
        raise SystemExit("No 'Vendor / Company Name' heading found in " + path)
    at = {key: next((i for i, h in enumerate(heads) if h.startswith(start)), None) for key, start in VENDOR_COLUMNS.items()}
    out = []
    for row in rows[n + 1:]:
        v = {key: str(row[i]).strip() if i is not None and i < len(row) and row[i] is not None else "" for key, i in at.items()}
        if v["name"]:
            out.append(v)
    return out


def _vendor_fields(v: dict, notes: list[str]) -> dict:
    """One usable phone and email; anything that fails a check is left blank and noted, so the vendor still goes in."""
    data = {"name": v["name"], "category": v["category"], "address": v["address"]}
    numbers = []
    for part in re.split(r"[/,;|]", v["phone"]):
        shown = re.sub(r"\(.*?\)", "", part).strip()
        if not shown:
            continue
        try:
            numbers.append((admin.phone_ok(shown), part.strip()))
        except core.RuleError:
            numbers.append((None, part.strip()))
    data["phone"] = next((p for p, _ in numbers if p), "")
    others = [text for p, text in numbers if p != data["phone"] or not p]
    if others:
        data["contact"] = "Also: " + ", ".join(others)
    found = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]*\w", v["email"])
    data["email"] = found.group(0) if found else ""
    gst = v["gstin"].upper().replace(" ", "")
    if gst and admin.gstin_ok(gst):
        data["gstin"] = gst
    elif gst:
        notes.append("%s: GSTIN %s fails its check digit, left blank" % (v["name"], gst))
    return data


def temporary_password() -> str:
    """Easy to read out and type: no look-alike characters, with letters and digits for the password rule."""
    letters, digits = "abcdefghjkmnpqrstuvwxyz", "23456789"
    mix = [secrets.choice(letters) for _ in range(8)] + [secrets.choice(digits) for _ in range(4)]
    secrets.SystemRandom().shuffle(mix)
    return "".join(mix)


def run(conn, vendors: list[dict], people: dict, password: str, apply: bool) -> dict:
    done = {"vendors": 0, "people": 0, "already": [], "skipped": [], "notes": [], "logins": []}
    boss = db.row(conn, "SELECT id FROM members WHERE role_key='admin' AND active=1 ORDER BY created_at LIMIT 1")
    if not boss:
        raise SystemExit("There is no active administrator to import as")
    try:
        with db.tx(conn):
            ctx = core.make_ctx(conn, boss["id"])
            cid = ctx.company_id
            _people(ctx, people, password, done)
            for v in vendors:
                if db.row(conn, "SELECT 1 FROM vendors WHERE company_id=? AND lower(name)=?", (cid, v["name"].lower())):
                    done["already"].append("vendor " + v["name"])
                    continue
                try:
                    admin.save_vendor(ctx, _vendor_fields(v, done["notes"]))
                    done["vendors"] += 1
                except core.RuleError as e:
                    done["skipped"].append("vendor %s: %s" % (v["name"], e))
            if not apply:
                raise _TrialRun()
    except _TrialRun:
        pass
    return done


def _people(ctx, people: dict, password: str, done: dict) -> None:
    conn, cid = ctx.conn, ctx.company_id
    site_id = None
    site = people.get("site")
    if site:
        row = db.row(conn, "SELECT id FROM sites WHERE company_id=? AND code=?", (cid, site["code"]))
        if row:
            site_id = row["id"]
            done["already"].append("site " + site["code"])
        else:
            office = db.row(conn, "SELECT id FROM offices WHERE company_id=? AND code=?", (cid, site["office"]))
            if not office:
                raise SystemExit("No office with code " + site["office"])
            site_id = admin.save_site(ctx, {"code": site["code"], "name": site["name"], "location": site.get("location"),
                                            "budget": site.get("budget", 0), "office_id": office["id"]})["id"]
    for r in people.get("roles", []):
        if not db.row(conn, "SELECT 1 FROM roles WHERE company_id=? AND key=?", (cid, r["key"])):
            admin.save_role(ctx, r["key"], {"name": r["name"], "permissions": r["permissions"], "default_po_limit": 0})
    for p in people.get("people", []):
        email = p.get("email", "").strip().lower()
        if not email:
            done["skipped"].append("person %s: no email address" % p["name"])
            continue
        if db.row(conn, "SELECT 1 FROM members WHERE lower(email)=?", (email,)):
            done["already"].append("person %s (their role and limit were not changed)" % p["name"])
            continue
        boss = db.row(conn, "SELECT id FROM members WHERE lower(email)=?", (p.get("reports_to", "").lower(),))
        own = password or temporary_password()
        data = {"name": p["name"], "email": email, "phone": p.get("phone"), "role_key": p["role"], "password": own,
                "reports_to": boss["id"] if boss else None, "site_ids": [site_id] if p.get("site") and site_id else []}
        if "po_limit" in p:
            data["po_limit"] = p["po_limit"]
        try:
            admin.create_user(ctx, data)
            done["people"] += 1
            done["logins"].append((p["name"], email, own))
        except core.RuleError as e:
            done["skipped"].append("person %s: %s" % (p["name"], e))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m app.importer")
    ap.add_argument("--vendors")
    ap.add_argument("--people")
    ap.add_argument("--apply", action="store_true", help="save; without this nothing is changed")
    ap.add_argument("--logins", help="new file to list each new person's temporary password in")
    args = ap.parse_args(argv if argv is not None else sys.argv[1:])
    password = "" if args.logins else os.environ.get("MIS_IMPORT_PASSWORD", "")
    if args.people and not password and not args.logins:
        raise SystemExit("Give --logins logins.csv for a separate password each, or set MIS_IMPORT_PASSWORD")
    people = json.loads(open(args.people, encoding="utf-8").read()) if args.people else {}
    vendors = read_vendors(args.vendors) if args.vendors else []
    conn = db.connect()
    if not db.USE_PG:
        db.init(conn)
    print("Target:", "Postgres schema " + db.PG_SCHEMA if db.USE_PG else db.DB_PATH)
    out = None
    if args.apply and args.logins:       # opened first, so accounts are never made with nowhere to list them
        if os.path.exists(args.logins):
            raise SystemExit(args.logins + " already exists. Choose another name so no passwords are overwritten.")
        out = open(args.logins, "x", newline="", encoding="utf-8")
    done = run(conn, vendors, people, password, args.apply)
    conn.close()
    if out:
        with out:
            csv.writer(out).writerows([("Name", "Email", "Temporary password")] + done["logins"])
        print("Temporary passwords are in", os.path.abspath(args.logins))
    for title in ("skipped", "notes", "already"):
        for line in done[title]:
            print("  %s: %s" % (title, line))
    print("%s %d vendors and %d people." % ("Added" if args.apply else "TRIAL RUN, nothing saved. Would add", done["vendors"], done["people"]))


if __name__ == "__main__":
    main()
