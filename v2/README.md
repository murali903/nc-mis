# Navya MIS, version 2 (Navya Procure)

A full rebuild of Navya Procure with an application server: every business rule runs
in Python (`server/app/domain`, `indents.py`, `pos.py`, `receipts.py`), the browser
only shows screens (`web/`), and the database is closed to the browser.
Start with `docs/design.md` for the decisions.

## Run it locally

```
cd v2/server
pip install -r requirements.txt
python -m app.seed                      # builds data/mis.db with the test logins and demo records
python -m uvicorn app.main:app --port 8000 --reload
```

Open http://localhost:8000. Test logins are the ones in the onboarding note
(`site1@`, `store1@`, `pm@`, `proc@`, `clerk1@`, `md@`, `admin@navyacon.com`); the
shared password is `MIS_SEED_PASSWORD`; if it is not set, a random one is printed when you run the seed.
`python -m app.seed --bare` loads people and places only, with no demo records.

## What is built

| Area | Where | State |
|---|---|---|
| Reporting line, routing, visibility, numbering | `server/app/domain/` | done, 28 rule tests |
| Indents: draft, submit, approve, return, reject, escalate, take over, assign, dispatch, close short, files | `indents.py` | done |
| Purchase orders: several per indent, routing by limit, quotation or declaration, issue, amend, cancel, link to indent, close, printed PO, WhatsApp text | `pos.py` | done |
| Receipts (GRN) with photos and damage handling; local purchases with bill | `receipts.py` | done |
| People, reporting line, roles and limits, sites, offices, vendors, settings | `admin.py` | done |
| Dashboard, waiting-for-me, reports, activity log, notifications | `views.py`, `web/js/` | done |
| Journey tests (the scenarios in the onboarding note) | `server/tests/test_journeys.py` | 14 passing |

```
cd v2/server
python -m pytest tests -q          # 51 tests
```

## Layout

```
server/app/
  main.py        one endpoint per action, one transaction each
  indents.py, pos.py, receipts.py, admin.py   the use-cases
  views.py       what each person may see and may do next
  core.py, db.py sign-in, numbering, notifications, SQLite storage
  domain/        the rules as plain functions (no database, no web)
web/             the screens: plain ES modules, no build step
db/0001_foundation.sql   the Postgres structure for deployment (see below)
```

## Deploying

The app is one container: the API serves the screens as well, so there is nothing else to host.

1. **Database.** Create a Supabase project and use its pooled connection string as `MIS_DATABASE_URL`.
   Tables are created on first start in the `mis` schema.
2. **Files.** Set `MIS_SUPABASE_URL` and `MIS_SUPABASE_SERVICE_KEY` (the service key stays on the server only).
   The private bucket `mis-files` is created on start. Without these two settings files are written to the
   host's disk, which is lost on redeploy, so do not run production that way.
3. **First people.** Run `python -m app.seed --bare` once to load the people and places, then change every
   password. Do not use the demo records or the default password in production. Set `MIS_SEED_PASSWORD` first.
4. **Run.** `docker build -t navya-procure .` then run it with the variables above and port 8000 (or `PORT`).
   Put it behind HTTPS. `GET /api/health` returns `{"ok": true}` when the database answers.
5. **Checks before go-live.** `python -m pytest tests -q` against a test database (`MIS_PG_SCHEMA=mis_test`), then
   sign in as each role and walk one indent from request to receipt.

### On Vercel

The repository root is set up for Vercel: `api/index.py` serves the screens and the API from one function,
and `vercel.json` sends every address to it. In the Vercel project, add these environment variables and redeploy:
`MIS_DATABASE_URL` (the pooled Supabase connection string), `MIS_SUPABASE_URL` and `MIS_SUPABASE_SERVICE_KEY`
(for file uploads). Without the database variable the app cannot start, because Vercel's disk is read-only.
Uploads are limited to 4 MB there. Running the seed resets the database, so do not run it against live data.

Settings are listed in `server/.env.example`. Never commit `.env`.

## Also in this build

- Search across indents, purchase orders, receipts, local purchases and vendors (top bar, or Ctrl/Cmd+K).
- Discussion thread on every submitted indent and purchase order; the people involved are notified.
- Overdue flags on indents and orders past their date, with an Overdue list on the dashboard.
- Site budgets (set under Sites and offices) against committed spend, on the dashboard and Reports.
- Vendor performance: orders, value, on-time delivery and damage rate.
- Material autocomplete from past indents and orders, and Duplicate indent.
