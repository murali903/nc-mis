# Labour Bills and DLR module: technical design

Status: Phase 1 built, all 7 steps (roles and team; masters and vendors; work orders; daily labour entry; the DLR with confirmation, revisions, register, PDF and Excel; timed notices). Step 6 was checked on the preview on 21 Dec 2026 (register, calendar, DLR, confirm, revision R1, PDF and Excel); the Site Engineer's side, the WhatsApp picture and the timed notices were not. The scheduler itself is not switched on (see section 8). Branch `labour-module`. Nothing here is merged to `main`.
Source requirements: "Labour Bills and DLR Module: Product Requirements", 14 Dec 2026
(called "the PRD" below), as amended by the decisions in section 10.

This document is kept current as the module is built. When code and this document
disagree, that is a defect in one of them: fix it in the same commit.

## 1. What the module is

One record of every labour vendor on every project: what was ordered (the work
order), who turned up each day (the DLR), and, in later phases, what was advanced,
billed, held back and paid.

Words used here:

| Word | Meaning |
|---|---|
| Project | A row in the shared `sites` table. The MIS calls it a site; the PRD calls it a project. They are the same thing. |
| Work order (WO) | The PRD's "PO": a labour order to one vendor under one work head. Always "work order" in this module, never "PO" (decision N1). |
| Vendor | A labour contractor, in `lb_vendors`. Not a material vendor. |
| DLR | Daily Labour Report for one project and one date. |
| PRW / NMR | Piece rate work / manpower supply per man-day. |

Phases: 1 foundation and DLR (this build); 2 weekly payments and advances; 3 RA
bills, SD, WO revision, opening balances; 4 Tally import and reports. Tables for
phases 2 to 4 are designed in section 4.4 and are not created yet.

Out of scope by instruction: offline entry and sync (PRD section 13).

## 2. Architecture

The module follows the conventions already in `v2/`: rules in plain Python, one
endpoint per action, one transaction per action, screens as plain ES modules with
no build step.

```
v2/server/app/labour/            everything server-side for this module
  __init__.py
  router.py        the only place endpoints are declared (/api/labour/...)
  access.py        who the caller is in this module: labour role per project,
                   head-office roles, scoping, and the money filter
  schema.py        applies the migration files to SQLite for local runs and
                   tests; reports whether the module's tables exist
  team.py          project labour fields, the team on a project, head-office
                   roles, work order limits (Admin)
  inputs.py        reading form values: text, dates, money, quantities, PAN,
                   GSTIN, mobile; every one refuses with a message, never crashes
  masters.py       work head names, work heads, sub-heads (typed or uploaded),
                   labour categories, settings
  sheets.py        reading a table out of an uploaded .xlsx or .csv file
  vendors.py       labour vendor master
  work_orders.py   work order use-cases: draft, submit, approve, return, cancel,
                   engineer assignment
  attendance.py    daily entry use-cases
  dlr.py           confirmation, locking, revisions (R1, R2), the DLR read model,
                   what waits on a person
  register.py      DLR register: month calendar, all projects for a date,
                   missing DLRs, monthly attendance register as Excel
  reminders.py     the 9:30, 10:00 and daily notices; run only when a scheduler
                   calls /cron/{job}
  mailer.py        the one place notices leave by email; switched off
  pdf.py           work order and DLR PDFs
  rules/           pure functions, no database, no web: tested on their own
    mandays.py     man-day arithmetic
    wo_state.py    work order statuses and allowed moves
    dlr_state.py   day statuses, locking, revision limits, back-date cut-off
    routing.py     who approves a work order (wraps app.domain.approvals with
                   the work order limit)
    scope.py       what each labour role may do and see

v2/server/tests/labour/          tests for the rules and the API journeys
v2/web/js/labour/                screens for this module only
v2/db/migrations/labour/         numbered SQL scripts, each with a rollback
v2/docs/labour/                  this document
```

### Touch points on shared code

The module is kept out of shared files except for these, each a few lines:

| Shared file | Change | Why |
|---|---|---|
| `v2/server/app/main.py` | one import and one call, `labour_router.register(app, read, write)`, placed before the static mount (done) | makes `/api/labour/*` reachable and hands the module the app's own `read` and `write` wrappers |
| `v2/web/js/app.js` | one import; `...labourRoutes` in the route list; `...labourNav()` in the menu; `await loadLabour()` in the two sign-in paths (done, 5 small edits) | makes the screens reachable; the menu group appears only for people with a labour role |
| `requirements.txt` and `v2/server/requirements.txt` | `openpyxl` added to the runtime list (done; it was a test-only dependency) | sub-head upload and Excel registers (D11) |
| `v2/web/js/pages-home.js` | one import and one line that puts the labour module's card (`labourHomeCard()`) above the period picker of the main dashboard; the labour rows in "Awaiting your decision" were already there | home screens (T83). The card is empty for someone with no labour role, so the dashboard is unchanged for them |
| `v2/web/js/lib.js` | `listTable` takes one more optional setting, `filterKey`, under which the chosen filters are kept for the browser tab (T98) | every other table is untouched: without the setting nothing is remembered |
| `vercel.json` | a `crons` block for the two reminder calls | D4 |

Nothing else in shared code is edited. In particular `db.py` is not touched: the
module's tables are **not** added to `db.SCHEMA` or `db._migrate`, so deploying
the code never changes the database (see section 7).

### If the tables are not there

`schema.installed(conn)` is true only when every migration this build of the code
needs is recorded in `lb_schema_migrations` (it asks the catalogue first, then
reads the table). Until all of them have been run, `GET /api/labour/status` answers
`{"installed": false}`, every other `/api/labour/*` endpoint answers 404 "The
labour module is not set up on this database yet", the menu group is hidden, and
every existing screen behaves exactly as before. This also covers a newer build
meeting an older database: after a deployment that needs migration N, the whole
module is off until N has been run, and `status` lists `pending_migrations`.
(404, not 503: the existing
fuzz test requires that no endpoint ever answers 5xx, and on such a database the
module does not exist.)

## 3. How it connects to shared tables

| Shared table | How this module uses it | Changes |
|---|---|---|
| `sites` | The project. Code is used in every document number. | Four new nullable columns (D1): `client`, `start_date`, `tally_cost_centre`, `project_status`. `project_status` NULL means "follow `active`": active = Active, inactive = Closed. |
| `members` | The user. Sign-in, name, reporting line (`reports_to`). | None. Work order limits live in `lb_member_limits`. |
| `member_sites` | Not used. Labour team membership is `lb_project_members`. | None |
| `roles` | Only the `admin.manage` permission is read: a holder is the module's Admin. | None |
| `sessions` | Sign-in tokens, through the existing `core.ctx_for_token`. | None |
| `settings` | Company settings for this module, keys prefixed `labour.`. | New rows only |
| `counters` | Running numbers, keys prefixed `lb:`. | New rows only |
| `documents` | Attachments and photos, `entity_type` prefixed `lb_`. | New rows only |
| `comments`, `timeline` | Comment thread and history per record, `entity_type` prefixed `lb_`. | New rows only |
| `notifications` | The in-app bell. | New rows only |
| `events` | Audit log, `type` prefixed `labour.`, with old and new values in the payload. | New rows only |
| `request_keys` | Idempotent writes, through the existing `write()` wrapper. | New rows only |

Known side effect of the four `sites` columns: two existing endpoints read sites
with `SELECT s.*` (`GET /api/lookups` and the material PO detail), so once the
migration is run their answers carry four extra keys (`client`, `start_date`,
`tally_cost_centre`, `project_status`), empty until someone fills them. No
existing screen reads them, and none is a money value, but a site's client name
and Tally cost centre become readable by anyone who can already see that site.
Closing this needs a change in shared code (naming the columns in those two
queries), which is outside this module and is raised with the owner of that code.

No shared column is renamed, dropped or retyped. No shared row is updated or
deleted by this module, except the four new columns on `sites`.

## 4. Data model

Conventions, matching the existing tables: ids are 12-character text
(`db.new_id()`); every table carries `company_id`; timestamps are text in IST
(`core.now()`); booleans are 0/1 integers. Unlike the existing tables, money is
`NUMERIC(14,2)` and quantity `NUMERIC(14,3)`, never floating point.

### 4.1 People and projects

**lb_project_members**: the labour team of a project. One row per user per project.

| Column | Notes |
|---|---|
| id, company_id | |
| site_id → sites | the project |
| member_id → members | |
| role | `pm`, `qs`, `site_engineer` |
| active | 0/1 |
| created_by, created_at, updated_at | |

Unique (site_id, member_id): one labour role per user per project; a user can
hold different roles on different projects.

**lb_global_roles**: head-office roles, which have no project.

| Column | Notes |
|---|---|
| id, company_id, member_id → members | |
| role | `managing_partner`, `accounts`, `viewer`, `backup_approver` |
| created_by, created_at | |

Unique (member_id, role). Admin is not stored here: it is anyone holding the
existing `admin.manage` permission.

**lb_member_limits**: work order approval authority (A1.1, A1.2).

| Column | Notes |
|---|---|
| member_id → members (PK) | |
| wo_limit | NUMERIC(14,2), NULL = no authority of their own |
| wo_unlimited | 0/1 |
| updated_by, updated_at | |

No row means no authority: nobody gains approval power by accident.

### 4.2 Masters

**lb_work_head_names**: company-wide list (Shuttering, Brickwork...).
id, company_id, name (unique per company, case-insensitive), active.

**lb_work_heads**: a trade within a project.
id, company_id, site_id → sites, name_id → lb_work_head_names, description,
status (`active`, `closed`), created_by, created_at. Unique (site_id, name_id).

**lb_sub_heads**: a measurable item under a work head.
id, company_id, work_head_id → lb_work_heads, name, unit (`sq m`, `cu m`, `kg`,
`tonne`, `running m`, `number`), boq_quantity NUMERIC(14,3), specification,
active, created_by, created_at. Unique (work_head_id, name).

**lb_labour_categories**: company-wide.
id, company_id, name (unique), skill_level (`skilled`, `semi_skilled`,
`unskilled`), active, sort_order. Seeded with the nine categories in the PRD.

**lb_vendors**: labour contractors, shared across projects (D3).

| Column | Entered by | Notes |
|---|---|---|
| id, company_id | | |
| code | system | `LV-0001`, unique |
| name, contact_person, mobile, address | PM, QS, Accounts | mobile mandatory |
| trades | PM, QS, Accounts | JSON list of work head name ids |
| pan | Accounts | unique when present |
| gst_registered, gstin, gst_rate | Accounts | |
| tds_rate | Accounts | |
| bank_account_name, bank_account_no, bank_ifsc, bank_name | Accounts | sent only to Accounts and Managing Partner |
| tally_ledger_name | Accounts | unique when present |
| status | Accounts | `incomplete`, `active`, `blocked` |
| created_by, created_at, updated_at | | |

A Site Engineer never creates a vendor (D7).

**Company settings**: rows in the shared `settings` table.

| Key | Default |
|---|---|
| `labour.week_start` | `friday` |
| `labour.working_days_per_week` | `6` |
| `labour.dlr_entry_due` | `10:00` |
| `labour.dlr_approval_due` | `10:00` (next day) |
| `labour.backdate_days` | `2` (D8) |
| `labour.default_sd_pct` | `5` |
| `labour.billing_tolerance_pct` | `0` |
| `labour.wo_expiry_warning_days` | `30` |

### 4.3 Work orders and attendance (Phase 1)

**lb_work_orders**

| Column | Notes |
|---|---|
| id, company_id | |
| number | `CIF/WO/014`, unique; given at first submission |
| site_id → sites, work_head_id → lb_work_heads, vendor_id → lb_vendors | fixed for the life of the WO |
| wo_date, start_date | |
| in_charge_id → members | defaults to the project PM |
| status | `draft`, `pending_approval`, `active`, `closed`, `cancelled`. "Expired" is not stored: it is `active` with the current revision's expiry date passed, computed on read. |
| current_revision_id → lb_wo_revisions | the version in force; NULL until first approval |
| waiting_on → members | who must decide next |
| created_by, submitted_by, submitted_at, decided_by, decided_at, last_remarks | |
| created_at, updated_at | |

**lb_wo_revisions**: full snapshot of terms per version. Phase 1 only ever
writes revision 0; revisions R1 onward arrive in Phase 3 with no table change.

| Column | Notes |
|---|---|
| id, wo_id → lb_work_orders, revision_no | unique (wo_id, revision_no) |
| validity_months, expiry_date | expiry computed from start date |
| expected_strength | |
| weekly_advance_per_person | NUMERIC(14,2) |
| sd_pct | NUMERIC(5,2) |
| terms | free text printed on the WO |
| value | NUMERIC(14,2), sum of items, stored at submission |
| reason, apply_to_earlier | for R1 onward |
| status | `draft`, `pending_approval`, `approved`, `returned`, `superseded` |
| approved_by, approved_at | |

**lb_wo_items**: stored per revision.

| Column | Notes |
|---|---|
| id, revision_id → lb_wo_revisions, line_no | |
| basis | `prw`, `nmr`, `nmr_ot` |
| sub_head_id → lb_sub_heads | PRW only; once per WO |
| labour_category_id → lb_labour_categories | NMR and overtime only; once per basis per WO |
| unit | copied from the sub-head; `man-day` or `hour` otherwise |
| quantity NUMERIC(14,3), rate NUMERIC(14,2) | amount = quantity x rate, computed |

**lb_wo_engineers**: Site Engineers assigned to a work order. Not part of a
revision: the PM changes it at any time.
wo_id, member_id, assigned_by, assigned_at, removed_at. One open row per (wo, member).

**lb_attendance_days**: one per project per date.

| Column | Notes |
|---|---|
| id, company_id, site_id → sites, day (date) | unique (site_id, day) |
| status | `open`, `approved`, `no_work` ("not entered" = no row or no entries; "awaiting" = open with entries; computed) |
| revision_no | 0 to 2 |
| no_work_reason, no_work_note | rain, holiday, client hold, other |
| approved_at | when the last confirmer approved |
| locked_by_list_id, locked_by_bill_id | Phase 2 and 3: set when the day is inside an approved weekly list or bill |

**lb_attendance_entries**: one per Site Engineer per work order per day.

| Column | Notes |
|---|---|
| id, day_id → lb_attendance_days | |
| wo_id → lb_work_orders | NULL while provisional |
| vendor_id → lb_vendors, work_head_id → lb_work_heads | always set, so provisional entries can be listed and later attached |
| engineer_id → members | whose area this entry is for |
| entered_by → members, on_behalf_of → members | fill-on-behalf keeps both names |
| activity_note | mandatory only when more than one engineer is assigned to the WO |
| nmr_purpose | mandatory when any NMR count is entered |
| photo_document_id → documents | optional |
| no_labour | 1 = explicit zero |
| provisional | 1 = vendor on site without an active WO |
| confirmer_id → members | the engineer's boss at entry time (A1.3) |
| confirmed_by, confirmed_at | |
| created_at, updated_at | |

Unique (day_id, wo_id, engineer_id) for normal entries; unique (day_id,
vendor_id, work_head_id, engineer_id) for provisional ones.

**lb_attendance_lines**
id, entry_id, labour_category_id, prw_full, prw_half, nmr_full, nmr_half
(whole numbers), nmr_ot_hours NUMERIC(6,2). Unique (entry_id, labour_category_id).

Man-days = full + 0.5 x half, for PRW and NMR separately.

**lb_attendance_revisions**: R1 and R2 after locking; old and new kept.
id, day_id, revision_no (1 or 2), reason, status (`pending`, `approved`,
`returned`), entered_by, entered_at, decided_by, decided_at, before (JSON
snapshot of the affected entries and lines), after (JSON).

**lb_engineer_absences**: "mark absent" for one day.
id, site_id, day, member_id, marked_by, marked_at. Unique (site_id, day, member_id).

**lb_schema_migrations**: which migration scripts have been applied.
version (PK), name, applied_at.

### 4.4 Later phases (designed, not created)

Listed so Phase 1 tables need no rework. Each hangs off `lb_work_orders`.

| Phase | Table | Key fields | Link back |
|---|---|---|---|
| 2 | lb_weekly_lists | site, period_from, period_to, number `WP/CIF/0051`, status | sets `lb_attendance_days.locked_by_list_id` |
| 2 | lb_weekly_rows | list, wo, man_days, rate, recommended, actual, hold, remarks | creates one lb_advances row on approval |
| 2 | lb_advances | wo, type (weekly, ad_hoc, unapproved), source, approved_amount, status, reference `ADV/CIF/0012` | |
| 2 | lb_payables | type, source record, site, vendor, wo, amount, reference, status | one queue for all payable kinds |
| 2 | lb_payments, lb_payment_allocations | voucher date and number, vendor, amount; payment, payable, amount | manual entry in Phase 2, import in Phase 4 |
| 3 | lb_bills | wo, rab_no, bill_date, period, final flag, status, revision used, invoice details, lines A to G, net payable, rate snapshots | sets `locked_by_bill_id` for NMR days |
| 3 | lb_bill_items, lb_bill_extras, lb_bill_rate_diffs, lb_bill_debits | per PRD section 12 | bill_items → lb_wo_items |
| 3 | lb_advance_recoveries | bill, advance, amount | oldest paid advance first |
| 3 | lb_sd_transactions | wo, type (retained, released), bill, amount, status, reference `SDR/CIF/0004` | |
| 3 | lb_wo_opening | wo, item, quantity billed to date, advance outstanding, SD held | opening balances |
| 4 | lb_tally_batches | file, user, time, row counts, status | payments carry batch id |

Large files (measurement sheets up to 50 MB) cannot pass through the Vercel
function, which accepts 4 MB. Phase 3 will upload straight to Supabase Storage
with a signed URL and record the reference in `documents`; no Phase 1 table
changes for that.

## 5. Permission model

Enforced in the server (`access.py` and `rules/scope.py`). The browser only hides
what the server would refuse.

### Who the caller is

1. **Admin**: holds `admin.manage`. Labour team assignments, head-office roles,
   limits, masters, settings.
2. **Head-office role** from `lb_global_roles`: `managing_partner` (all projects,
   sees everything), `accounts` (all projects; vendor tax, bank and Tally
   fields), `viewer` (all projects, read-only), `backup_approver` (all projects,
   read-only; may take over an item waiting on someone below them).
3. **Project role** from `lb_project_members`: `pm`, `qs` or `site_engineer` on
   that project only. Other projects do not exist for them: lists omit them and
   direct links answer 404.

A caller with none of these gets 403 on every labour endpoint.

### What each role may do (Phase 1)

| Function | Managing Partner | PM | QS | Site Engineer | Accounts | Viewer |
|---|---|---|---|---|---|---|
| Project fields | view | view | view | | view | view |
| Work heads, sub-heads | view | edit | edit | | view | view |
| Vendor general fields | view | edit | edit | pick from list only | edit | view |
| Vendor tax, bank, Tally fields | view | view, no bank | view, no bank | | edit | view, no bank |
| Work order | approve by routing | draft, submit, assign engineers | draft only | sees own assigned WOs, no money | view | view |
| Daily entry | view | enter, fill on behalf | enter, fill on behalf | enter for assigned WOs | view | view |
| DLR confirmation | by routing | by routing | | | | |
| DLR register | view | view | view | | view | view |

### Approval routing (A1, A1.1, A1.3)

Approvals reuse the existing reporting line (`members.reports_to`) through
`app.domain.hierarchy` and `app.domain.approvals`; the module supplies the limit.

- **Work order.** Whoever submits may issue it directly if its value is within
  their own `lb_member_limits` authority. Otherwise it waits on the nearest
  person above them whose work order limit covers the value. Nobody approves a
  work order they submitted unless it is within their own limit. Anyone above the
  person it is waiting on may take it over, with a reason, as in the existing app.
- **DLR.** Each entry is confirmed by the boss of the engineer it belongs to
  (`confirmer_id`, fixed at entry time). A project-day is approved, and locked,
  when every entry of the day is confirmed and every assigned engineer has an
  entry or a "no labour today" mark for each of their work orders. Open point
  A1.3a: this means a day can have more than one confirmer.

### The money filter

No rupee value ever leaves the server for a caller whose only role on that
project is `site_engineer`. This is done in one place: every work order, vendor
and DLR response is built by a serializer in `access.py` that takes the caller's
role and drops rate, amount, value, weekly advance, SD percentage, TDS, GST and
bank fields. Tests assert that no such key appears anywhere in a Site Engineer's
responses, including nested objects and PDFs.

Bank details go only to `accounts` and `managing_partner`.

## 6. API endpoints (Phase 1 plan)

All under `/api/labour`. Reads go through the existing `read()` wrapper, writes
through `write()` (one transaction, idempotency key honoured). Errors use the
existing `{detail: "..."}` shape. This list is updated as endpoints are built.

| Area | Endpoints |
|---|---|
| Module | `GET /status` (installed, caller's roles and projects) **built** |
| Team | **built:** `GET /projects`, `GET /projects/{site}` (with team), `PUT /projects/{site}` (labour fields), `PUT /projects/{site}/team` (`{member_id, role}`; empty role takes the person off), `GET /people` (Admin: everyone, their head-office roles and limits), `PUT /global-roles` (`{member_id, role, on}`), `PUT /limits` (`{member_id, wo_limit, wo_unlimited}`) |
| Masters | **built:** `GET/POST /work-head-names`, `GET/POST /projects/{site}/work-heads`, `GET/PUT /work-heads/{id}` (GET includes its sub-heads), `POST /work-heads/{id}/sub-heads`, `PUT /sub-heads/{id}`, `POST /work-heads/{id}/sub-heads/upload` (multipart `file`, .xlsx or .csv, all or nothing), `GET/POST /labour-categories`, `PUT /labour-categories/{id}`, `GET/PUT /settings` |
| Vendors | **built:** `GET /vendors`, `GET /vendors/pick` (id, code, name only: all a Site Engineer gets), `GET /vendors/{id}`, `POST /vendors` (general fields), `PUT /vendors/{id}` (general fields need PM, QS or Accounts; tax, bank, Tally and status fields in the same call need Accounts) |
| Work orders | **built:** `GET /work-orders` (also lists the projects the caller may draft on), `GET /work-orders/options/{site}` (what the form needs), `GET /work-orders/{id}`, `POST /work-orders`, `PUT /work-orders/{id}` (draft only), `DELETE /work-orders/{id}` (own never-submitted draft), `POST /work-orders/{id}/{submit, approve, return, take-over, cancel}` (`{remarks}`), `PUT /work-orders/{id}/engineers` (`{member_ids}`), `GET /work-orders/{id}/pdf` (refused for a caller who may not see money) |
| Daily entry | **built:** `GET /projects/{site}/days/{date}/my` (my vendors, what is saved, and the previous day's lines to copy; `?engineer_id=` for a PM or QS filling on behalf), `PUT /entries` (save or change one entry with its lines), `POST /entries/provisional`, `DELETE /entries/{id}` (an unconfirmed provisional entry only), `POST /projects/{site}/days/{date}/no-work` (`{reason, note}`; empty reason removes the mark), `POST /work-orders/{id}/attach-provisional`. Copy-yesterday is done on the screen from the `previous` lines; there is no separate endpoint |
| Status board | **built:** `GET /projects/{site}/days/{date}/board`, `POST .../remind` (`{member_id}`), `POST .../mark-absent` (`{member_id, absent}`) |
| DLR | **built:** `GET /projects/{site}/days/{date}/dlr` (the report, with what the caller may do), `POST .../confirm`, `POST .../unconfirm`, `POST /revisions` (`{entry_id, reason, lines, no_labour, activity_note, nmr_purpose}`), `POST /revisions/{id}/{approve, return}` (`{remarks}`, needed to return), `GET /projects/{site}/days/{date}/dlr/pdf` |
| DLR register | **built:** `GET /dlr/waiting` (days and revisions waiting on the caller), `GET /dlr/projects?day=` (one line per project), `GET /dlr/missing` (last 14 days), `GET /projects/{site}/dlr/calendar?month=YYYY-MM`, `GET /projects/{site}/dlr/register?month=YYYY-MM` (Excel, one sheet per vendor) |
| Weekly payments | **built:** `GET /payments` (lists, advances, what is to be paid), `GET /payments/preview/{site}` (the next period and unapproved days), `POST /payments` (`{site_id, period_to}` generate), `GET /payments/{id}`, `DELETE /payments/{id}` (discard a draft), `POST /payments/{id}/{regenerate, pm-approve, approve, return}`, `PUT /payment-rows/{id}` (`{actual_amount, remarks, hold, hold_reason}`), `GET /payments/{id}/pdf`, `GET /payments/{id}/excel` |
| Advances | **built:** `GET /work-orders/{id}/advances` (the ledger), `POST /advances` (`{wo_id, amount, reason, needed_by}`), `POST /advances/{id}/{approve, reject, paid}` |
| Work order revisions | **built:** `PUT /work-orders/{id}/revision` (start or change the draft revision: terms, items, `reason`, `apply_to_earlier`), `POST /work-orders/{id}/{revision-submit, revision-approve, revision-return, revision-discard}`. The work order's own answer carries `pending_revision` (old and new side by side) and `revisions` (history) |
| RA bills | **built:** `GET /bills`, `POST /bills` (`{wo_id, period_to, is_final}`), `GET /work-orders/{id}/bills`, `GET/PUT/DELETE /bills/{id}`, `POST /bills/{id}/{submit, certify, approve, return, paid}`, `POST /bills/{id}/sheets/upload?title=` (multipart `file`), `GET /bill-sheets/{id}/file`, `GET /bills/{id}/pdf` |
| Security deposit | **built:** `POST /sd-releases` (`{wo_id, amount, reason}`), `POST /sd-releases/{id}/{approve, reject, paid}` |
| Payables and Tally import | **built:** `GET /payables`, `GET /payables/export` (xlsx in the import format), `GET /tally/template`, `GET /tally` (needs review, payments, import log), `POST /tally/preview` and `POST /tally/import` (file upload; the preview saves nothing, confirm sends the file again), `POST /tally/manual`, `POST /tally/payments/{id}/{resolve, not-labour, reopen}`, `POST /tally/allocations/{id}/reverse`, `POST /tally/imports/{id}/rollback` |
| Home | **built:** `GET /home`: one answer with a part per role held (partner, site, engineer, accounts) |
| Weekly billing | **built:** `POST /work-orders/{id}/weekly-billing` (`{on}`), `GET /work-orders/{id}/weekly` (the week-by-week statement). The weekly payment list endpoints are unchanged; their rows now carry `kind` (`advance` or `bill`) and the list `advance_total` and `bill_total` |
| Money of a work order, cancelling a payment | **built:** `GET /work-orders/{id}/money` (summary and every payment made, oldest first), `POST /advances/{id}/cancel` (`{remarks}`). Payment lists now carry `pay_rows`, `pay_rows_paid`, `pay_rows_cancelled`, `paid_total`, `unpaid_total`, `pay_state`; `GET /home` gives the Managing Partner `unpaid` (by age) and `cancelled` |
| Waiting | **built:** `GET /waiting` (everything to decide: work orders, DLRs, revisions, payment lists, advances; shown on the main dashboard) |
| Timed notices | **built:** `GET or POST /cron/{entry, board, daily}`. Answers only to `Authorization: Bearer <secret>` where the secret is the environment variable `MIS_CRON_SECRET` or `CRON_SECRET`; with neither set the address does not exist (404). Not signed-in: it is called by a scheduler, not a person |

## 7. Database migrations

The existing app creates and alters its tables itself at start-up. This module
does not: its changes are numbered SQL scripts in `v2/db/migrations/labour/`,
each with a rollback, run by hand.

Rules:

- Additive only. New `lb_` tables; on shared tables only new nullable or
  defaulted columns. No rename, drop or type change of anything existing.
- Every script is safe to run twice (`IF NOT EXISTS`) and records itself in
  `lb_schema_migrations`.
- Every script has a rollback file that removes exactly what it added.
- Scripts are written for Postgres and use the session's `search_path`, so the
  same file runs against the test schema and the live schema.
- Local SQLite and the automated tests apply the same files through
  `labour/schema.py`, so tests exercise the real structure.

Procedure, every time (Murali runs it; nothing is run against live by the developer):

1. Back up the live schema.
2. Run the script on the test schema (`mis_dev`).
3. Open the existing screens on the test address and check they still work.
4. Run the script on the live schema (`mis`).
5. Check the existing screens on the live address.
6. If anything is wrong at step 3 or 5, run the rollback file.

| # | File | Adds | Status |
|---|---|---|---|
| 0001 | `0001_labour_foundation.sql` | `lb_schema_migrations`; four nullable columns on `sites`; `lb_project_members`, `lb_global_roles`, `lb_member_limits` | run on `mis_test` (with rollback) and `mis_dev` on 20 Dec 2026; old screens checked on the preview; **not on live** |
| 0002 | `0002_labour_masters.sql` | work head names, work heads, sub-heads, labour categories (nine starting rows per company), vendors. Settings need no rows: defaults are in code and only changed values are stored | run on `mis_dev` on 20 Dec 2026 and checked on the preview; **not on live** |
| 0003 | `0003_labour_work_orders.sql` | work orders, revisions, items, engineers | run on `mis_dev` on 20 Dec 2026 and checked on the preview; **not on live** |
| 0004 | `0004_labour_attendance.sql` | attendance days, entries, lines, revisions, absences (the revisions table is used from step 6) | written 21 Dec 2026; tested on SQLite; not yet run on Postgres |
| 0005 | `0005_labour_hours_and_trades.sql` | `lb_wo_items.hours_per_day` (8 or 12 hours in a man-day, manpower items only); twelve standard trades in `lb_work_head_names` | Run on `mis_dev` 22 Dec 2026 |

## 8. Schedu| 0006 | `0006_labour_payments.sql` | `lb_payment_lists`, `lb_payment_rows`, `lb_advances` | Written 22 Dec 2026; not run anywhere yet |
| 0007 | `0007_labour_bills.sql` | five columns on `lb_wo_revisions`; `lb_bills`, `lb_bill_lines`, `lb_bill_debits`, `lb_bill_recoveries`, `lb_bill_sheets`, `lb_sd_releases` | Written 23 Dec 2026; not run anywhere yet |
| 0008 | `0008_labour_tally.sql` | one column on `lb_advances` (`unapproved`); `lb_tally_imports`, `lb_tally_payments`, `lb_tally_allocations` | Written 23 Dec 2026; not run anywhere yet |
| 0009 | `0009_labour_weekly_billing.sql` | three columns: `lb_work_orders.weekly_billing`, `lb_payment_rows.bill_id`, `lb_bills.list_id` | Written 29 Dec 2026; not run anywhere yet |
| 0010 | `0010_labour_cancel_payment.sql` | three columns on `lb_advances`: `cancelled_by`, `cancelled_at`, `cancel_reason` | Written 29 Dec 2026; not run anywhere yet |
ler and email

Neither exists in the MIS today. The app is a Vercel function and has no
background process.

- **Timed notices (D4).** `reminders.py` has three jobs, each reached at
  `/api/labour/cron/{job}` and each safe to call more than once a day (nobody is
  told the same thing twice):
  `entry` (meant for 09:30 IST) tells every Site Engineer which of his vendors are
  not filled; `board` (10:00 IST) tells the PM and QS how many engineers are done;
  `daily` (any time after 10:00) tells the PM and the Managing Partner about past
  dates with no approved DLR, tells confirmers about days still waiting for them,
  and tells the PM and QS about provisional entries older than 7 days.
  They write in-app notifications only.
- **The scheduler is not switched on.** Nothing calls these addresses yet. Two
  ways to do it, both without code changes; the choice waits on V1:
  1. Vercel cron: add a `crons` list to the root `vercel.json` (a shared file, so
     it is left for the merge discussion) and set `CRON_SECRET` in Vercel. Vercel
     runs crons on the production deployment only, in UTC (09:30 IST = 04:00 UTC),
     and the Hobby plan allows each job once a day with loose timing.
  2. Supabase `pg_cron` with `pg_net`, calling the same addresses with
     `MIS_CRON_SECRET`. Exact times, works on any Vercel plan.
- **Email (D5).** `mailer.tell()` is what every timed notice goes through; it
  writes the in-app notification and, when `mailer.ENABLED` is set and `send()` is
  connected to a mail service, would email the same text. Today it is off.

## 9. Tests

In `v2/server/tests/labour/`, same style as the existing tests.

| File | Covers |
|---|---|
| `test_mandays.py` | man-day arithmetic, half days, PRW and NMR kept apart, totals |
| `test_wo_state.py` | every allowed and refused move of a work order; cancel only when nothing is recorded |
| `test_dlr_state.py` | locking, R1 and R2 then closed, back-date cut-off, day approved only when complete |
| `test_routing.py` | work order within and above the submitter's limit, take-over, DLR confirmer |
| `test_schema.py` | migrations add only what they should, run twice safely, roll back exactly (7 tests, passing) |
| `test_scope.py` | each role on its own and on another project (11 tests, passing) |
| `test_money_filter.py` | no money key in any Site Engineer response (5 tests, passing) |
| `test_team.py` | team, head-office roles, limits, project fields, visibility, audit, junk input, module switched off (19 tests, passing) |
| `test_masters.py` | work heads, sub-heads, Excel and CSV upload (all or nothing), categories, settings, closed project read-only, junk input (21 tests, passing) |
| `test_vendors.py` | who adds and edits what, pick list for Site Engineers, bank details only to Accounts and Managing Partner, PAN/GSTIN/IFSC checks, uniqueness, junk input (16 tests, passing) |
| `test_routing.py` | who decides a work order: own limit, next person who covers it, people passed over, no authority, take-over (10 tests, passing) |
| `test_wo_state.py` | expiry date, shown status, amounts to the paisa, item rules, what each status allows (8 tests, passing) |
| `test_work_orders.py` | drafting, submitting, routing by limit, approving by someone off the project, returning, take-over, cancelling, engineers, what each role sees, BOQ warning, junk input (31 tests, passing) |
| `test_pdf.py` | the printed work order carries the right figures; a draft says so; none for a Site Engineer (3 tests, passing) |
| `test_mandays.py` | man-day arithmetic, PRW and NMR kept apart (5 tests, passing) |
| `test_dlr_state.py` | what a day looks like, back-date window, when an entry may change, no-work, missing assignments, revision limits (8 tests, passing) |
| `test_attendance.py` | entering, on behalf, two engineers on one vendor, daily-wage rules, dates, no-work day, provisional vendors and attaching them, the entry screen, the board, remind, mark absent, junk input (25 tests, passing) |
| `test_dlr.py` | who confirms, two bosses, taking a confirmation back, locking, the report's figures, provisional heading, revisions R1 and R2 then closed, returned revisions, payment-list lock, register calendar, all projects, missing DLR, Excel register, printed DLR, timed notices sent once, junk input (24 tests, passing) |
| `test_payments.py` | recommended amount and rounding, periods, generating from approved days, row edits, PM then Managing Partner, advances and the lock on days, marking paid, the work order value limit, ad hoc advances, PDF and Excel with bank details only for some, nothing for Site Engineers, closed project, junk input (14 tests, passing) |
| `test_wo_revisions.py` | old version in force until approval, routing by the new value, reason and real change needed, vendor and work head fixed, return, what a Site Engineer and outsiders get, new weekly advance in the next list (7 tests, passing) |
| `test_bills.py` | the computation and its example, Part A limits, extras and debits, the three steps, recovery and SD and locking on approval, next bill, one open bill, expired work order, revision against a bill, rate difference, GST, final bill, payments, SD release, measurement sheets, printed bill, nothing for Site Engineers, junk input (19 tests, passing) |
| `test_tally.py` | reading the file (missing column, bad rows, Excel cells), matching by reference and by exact amount, duplicates, not a labour vendor, preview posts nothing, confirm, needs review (split, unapproved payment, not labour), reversal, roll back, the register written by the Record payment buttons, keyed payment, the queue and its export, the home screen per role, the watch list |
| `test_weekly.py` | the flag and who sets it, the list in two parts, the list's approvals carrying the bill with no measurement sheet, a typed measured quantity bringing the sheet back, hold, return, regenerate, discard, ad hoc advance recovered in the week's bill, no empty list and empty weeks stepped over, the statement, the printed list and Excel |
| `test_web_links_labour.py` | every labour link has a page; no labour address outside the module folder (4 tests, passing) |
| `test_journeys_labour.py` | end to end through the API on a fresh database |
| `test_existing_untouched.py` | the existing endpoints answer the same with the module installed and not installed |

GitHub runs tests on `main`, `dev` and pull requests only. To have them run on
this branch, a draft pull request (never merged without discussion) is the route.

## 10. Decision log

| # | Date | Decision | Reason |
|---|---|---|---|
| B1 | 20 Dec 2026 | Phase 1 only: roles and project assignments, masters, work order creation and approval, daily labour entry, DLR. | Murali's brief |
| B2 | 20 Dec 2026 | No offline entry or sync. | Murali's brief; PRD section 13 ignored |
| B3 | 20 Dec 2026 | Work location / activity is mandatory only when more than one Site Engineer is assigned to the work order. | Murali's brief; the PRD contradicts itself |
| B4 | 20 Dec 2026 | Pilot project is CIF. | Murali's brief |
| B5 | 20 Dec 2026 | Reuse the shared sites and users; no parallel project or user tables. | Murali's brief |
| B6 | 20 Dec 2026 | Database changes are additive, in numbered scripts with rollbacks, run by Murali. | Murali's brief |
| A1 | 20 Dec 2026 | Approvals use the existing MIS routing (reporting line and rupee limits), not a fixed PM-then-Managing-Partner chain. | Murali: one approval system across the MIS |
| A1.1 | 20 Dec 2026 | A work order within the PM's limit is final at the PM; above it, it goes up the line. Overrides PRD assumption 9. | Murali |
| A1.3 | 20 Dec 2026 | The DLR is confirmed by the Site Engineer's boss in the reporting line. | Murali |
| N1 | 20 Dec 2026 | "Work order", not "purchase order", everywhere in this module. | Murali: labour is always a work order; removes the clash with material POs |
| D1 | 20 Dec 2026 | Four nullable columns on `sites` for client, start date, Tally cost centre and project status. | Reuses the shared table; existing screens ignore them |
| D2 | 20 Dec 2026 | Role per user per project in `lb_project_members`; head-office roles in `lb_global_roles`. Existing MIS roles untouched. | The shared tables hold one role per user for the whole company |
| D3 | 20 Dec 2026 | Labour vendors in their own table. | Keeps contractors out of material PO lists and bank details out of a table site staff can read |
| D4 | 20 Dec 2026 | Reminders by scheduled calls to an endpoint; in-app only for now. | No scheduler exists; the app is serverless |
| D5 | 20 Dec 2026 | Email hook built switched off. | No email service exists; provider not chosen |
| D6 | 20 Dec 2026 | Delegation to backup approvers wanted in Phase 1; see open point A1.4. | |
| D7 | 20 Dec 2026 | A Site Engineer never creates a vendor. He picks from a list and adds an entry; new vendors come from PM, QS or Accounts. | Murali, overriding the PRD |
| D8 | 20 Dec 2026 | An unapproved past day can be entered up to 2 days back. | PRD leaves the cut-off undefined |
| D9 | 20 Dec 2026 | "Mark absent" moves pending vendors to every QS on the project; if none, the PM. | PRD assumes exactly one QS |
| D10 | 20 Dec 2026 | A PM's own DLR revision needs a separate approve step. | Two logged steps |
| D11 | 20 Dec 2026 | Excel library added to the live server. | Sub-head upload and registers |
| D12 | 20 Dec 2026 | CIF already exists as a site in live. | Murali confirmed |
| T1 | 20 Dec 2026 | The module's tables are not added to `db.SCHEMA`; an uninstalled module answers 503 and hides its menu. | Deploying code must never change the database (B6) |
| T2 | 20 Dec 2026 | Money in NUMERIC(14,2), quantity in NUMERIC(14,3). | PRD storage conventions; existing tables use floating point |
| T3 | 20 Dec 2026 | "Expired" is computed from the expiry date, not stored. | No job is needed to flip a status at midnight |
| T4 | 20 Dec 2026 | Work order terms and items are stored per revision from the start, with only revision 0 written in Phase 1. | Phase 3 revisions then need no table change |
| T5 | 20 Dec 2026 | Work order limits in `lb_member_limits`, not new columns on `members`. | Keeps the most-edited shared table untouched |
| T7 | 20 Dec 2026 | The router is attached by `register(app, read, write)` rather than importing `main`. | Avoids a circular import and keeps the module on the app's own sign-in, transaction and repeat-safe-write wrappers |
| T8 | 20 Dec 2026 | An uninstalled module answers 404, not 503. | The existing fuzz test fails the build on any 5xx answer |
| T9 | 20 Dec 2026 | Removing someone from a project sets their row inactive; it is not deleted. Head-office role rows are deleted when switched off; both are in the audit log with old and new values. | History of project assignments is kept; "no deletion" applies to records, not to switches |
| T10 | 20 Dec 2026 | Admin can set the module up and see every project but cannot draft, submit, enter or edit masters. | PRD: Admin does users, assignments, masters and settings only |
| T11 | 20 Dec 2026 | The module is on only when every migration the code needs has been run; otherwise all of it is off. | A newer build must never run against an older structure; a partial module would fail with server errors |
| T12 | 20 Dec 2026 | Sub-head upload accepts .xlsx and .csv; the template is a CSV made in the browser; an upload is all or nothing and lists every bad row. | A CSV template opens in Excel and needs no server file; a half-loaded BOQ is worse than none |
| T13 | 20 Dec 2026 | Settings are stored only when changed from the default, as `labour.<key>` rows in the shared `settings` table. | No seed rows to migrate; rollback deletes by prefix |
| T14 | 20 Dec 2026 | A vendor can be made Active only when PAN, TDS rate and Tally ledger name are filled (and GSTIN and GST rate if GST registered). Bank account numbers are never copied into the audit log. | PRD: Incomplete until Accounts fills tax and Tally fields |
| T15 | 20 Dec 2026 | Work head names, sub-heads, labour categories and vendors are never deleted; they are made inactive, closed or blocked. | PRD: nothing submitted is deleted; later records will point at them |
| T16 | 20 Dec 2026 | Every endpoint except `status` is wrapped by `access.installed_only` in the router. | A use-case that looks up a record first would otherwise fail with a server error on a database without the tables |
| T17 | 20 Dec 2026 | A person a work order is waiting on, or who has acted on it, can open it without holding any labour role. | Approval follows the reporting line (A1), and the approver up the line need not be on the project |
| T18 | 20 Dec 2026 | Remarks are compulsory to return, take over or cancel a work order; optional to approve. | PRD: a return always needs a comment. Whether every approval needs remarks is an open question for the owner |
| T19 | 20 Dec 2026 | A work order gets its number when first submitted, not when drafted, and keeps it through return, resubmission and cancellation. A never-submitted draft is deleted outright by its creator. | No gaps from abandoned drafts; PRD: drafts can be deleted by their creator, anything submitted cannot |
| T20 | 20 Dec 2026 | Vendor and work head are fixed once the work order has its number. | PRD: they cannot change; cancel and raise a new one |
| T21 | 20 Dec 2026 | An overtime item needs a manpower item for the same labour category. | Overtime is for workers supplied on daily wages |
| T22 | 20 Dec 2026 | Amounts round half a paisa up. | As on a bill; Python's default would round to the even paisa |
| T23 | 20 Dec 2026 | No printed work order for a caller who may not see money. | A work order with blank rates would look like a real zero-value document |
| T24 | 20 Dec 2026 | The work order PDF reuses the letterhead and table helpers of `app/pdfdocs.py`, imported in `labour/pdf.py` only. | One look for every company document; `test_pdf.py` fails if a helper changes |
| T25 | 20 Dec 2026 | The screens fetch the PDF with the sign-in header and open it from memory. | No sign-in token in any address |
| A1.3a | 20 Dec 2026 | With engineers on one work order reporting to different bosses, each boss confirms only their own engineers' entries; the day is approved when all are confirmed and nothing is missing. | Murali |
| T26 | 21 Dec 2026 | An entry's confirmer is fixed when the entry is first saved: the nearest active person above the engineer it belongs to. | A later change to the reporting line does not move entries already waiting |
| T27 | 21 Dec 2026 | A PM or QS may enter for any active work order of the project as themselves, as well as on behalf of an assigned engineer. | A work order with nobody assigned can still be filled; such entries are confirmed by the PM's or QS's own boss |
| T28 | 21 Dec 2026 | A provisional entry is refused when the vendor already has an active work order under that work head, and takes no daily-wage (NMR) counts. | Labour goes against the work order when there is one; NMR needs a work order item |
| T29 | 21 Dec 2026 | A provisional entry can be removed by whoever it belongs to (or a PM or QS) while unconfirmed; an entry against a work order is never removed, only changed or marked "no labour". | A wrong vendor picked by mistake must be undoable; a work order's day must not silently lose an assignment's entry |
| T30 | 21 Dec 2026 | "Mark absent" records the absence and notifies the QS (or PM); the absent engineer's vendors are then filled on his behalf. It does not reassign the work orders. | PRD: for that day only |
| T31 | 21 Dec 2026 | The photo on an entry is not built in step 5; the column is there. | The existing document endpoint only lets the uploader open an unattached file; a proper route comes with the DLR in step 6 |
| T32 | 21 Dec 2026 | A work order with labour recorded against it cannot be cancelled. | PRD: cancel only if no attendance exists (the check was a placeholder until the attendance tables existed) |
| T33 | 20 Dec 2026 | An entry always belongs to a Site Engineer assigned to the work order. A PM or QS can no longer save one under their own name; they use "Fill on behalf" from the status board. | Found on the preview: a PM's own entry left the engineer showing as pending, and the engineer could then enter the same labour again (double count) |
| T34 | 20 Dec 2026 | Steps 6 and 7 need no new tables: `lb_attendance_revisions` and the confirmation columns came with 0004. | No SQL to run for these steps |
| T35 | 20 Dec 2026 | Anyone up the Site Engineer's reporting line may confirm his entries or decide his revision; the nearest one is the person notified and shown. Their own name is recorded. | Same take-over rule as work orders (A1.4); a confirmer needs no labour role |
| T36 | 20 Dec 2026 | A boss can confirm only when each of his engineers has filled every assigned vendor (count or "No labour today"). The day is approved automatically when the last entry is confirmed and nothing is missing. There is no separate "approve" tap. | PRD 6: one tap; A1.3a |
| T37 | 20 Dec 2026 | A confirmation can be taken back while the day is still open (only possible with more than one confirmer). Once approved, only a revision changes it. | So a boss can let his engineer correct an entry before the other boss confirms |
| T38 | 20 Dec 2026 | A revision changes one existing entry. It is entered by that entry's engineer, the PM or the QS, and decided by the engineer's boss. A returned revision does not use up R1 or R2. One pending revision per day. | PRD 6; D10 (the PM's own revision still takes the separate approve step) |
| T39 | 20 Dec 2026 | A revision cannot add an entry for a vendor that had none on that day. | Kept small; such a day is corrected by revising the "No labour today" entry, which every assigned vendor has |
| T40 | 20 Dec 2026 | A work order holds up a day's confirmation only from its start date. | A work order approved this week must not reopen last week's days |
| T41 | 20 Dec 2026 | "Missing DLR" looks back 14 days and counts every calendar day, Sundays included. A day off is closed by marking it a no-work day (Holiday). | The PRD names no weekly day off |
| T42 | 20 Dec 2026 | The WhatsApp picture is drawn in the browser and handed to the phone's share sheet; on a computer it is downloaded. | No image library on the server; nothing new to install |
| T43 | 20 Dec 2026 | The timed notices avoid repeats by looking for the same notice to the same person in the last 20 hours, in the existing `notifications` table. | No new table, so no migration |
| T44 | 20 Dec 2026 | The Site Engineer does not open the DLR or the register; he sees his own entries and raises a revision from his entry screen. | PRD: register open to Managing Partner, PM, QS, Accounts, Viewer |
| T45 | 20 Dec 2026 | The optional photo on an entry is still not built. | Optional in the PRD; needs a file route of its own |
| T46 | 21 Dec 2026 | Role-by-role test (four testers acting as 13 people on one database, then a retest): 40 findings fixed. The main ones: a Site Engineer gets work order history without remarks, and no terms or percent settings; a closed project is read-only for every action and a project on hold takes no approvals; a confirm covers only the caller's own engineers, and stepping in for another boss is a separate, notified "take over"; only the person who confirmed can take it back; no entry before a work order's start date; overtime needs its daily-wage workers (16 h a worker at most); a provisional entry becomes the work order entry instead of a second count; people taken off a project lose its work orders and assignments; approval refused for a blocked vendor; the print names no approver until approved. | Reports in the test folder; tests in `test_dlr.py` (class Hardening) |
| T47 | 21 Dec 2026 | A no-work day can be marked up to 14 days back, so an old "Missing DLR" can be closed. | T41 |
| T48 | 22 Dec 2026 | Murali's review notes: (1) twelve standard trades are loaded and a new trade can be typed while adding a vendor; (2) the menu item is "Projects", not "Labour projects", and a project page lists its work orders; (3) every manpower line on a work order says whether one man-day is 8 or 12 hours (`lb_wo_items.hours_per_day`, migration 0005), printed on the work order and shown on the entry screen; (4) labour work orders, DLR confirmations and revisions waiting on a person appear on the main dashboard and "My approvals" (`GET /labour/waiting`, shown by a small hook in `pages-home.js` and `app.js`); (5) a vendor opens with its work orders and projects, and a place for payments. | Review of 22 Dec |
| T49 | 22 Dec 2026 | Touch points on shared code are now: `app/main.py` (register the router), `web/js/app.js` (import, routes, menu, status load, approvals badge), `web/js/pages-home.js` (labour rows in "Awaiting your decision" and "My approvals"), `web/css/app.css` (entry grid, Samanvitha), `requirements.txt`. | Kept in one list |
| T50 | 22 Dec 2026 | Weekly payment lists and advances (requirements section 7) built ahead of the original Phase 1 limit, at Murali's request. Server: `payments.py`, `rules/payments.py`, list PDF and Excel in `pdf.py`; screens: `pages-pay.js`; tables: migration 0006. | Section 7 |
| T51 | 22 Dec 2026 | A list counts man-days of approved days only. Days in the period that have labour but are not approved are listed as a warning and left out; regenerating the draft picks them up once approved. | PRD: "Man-days this week: confirmed attendance", and "warns if any day is not yet approved" |
| T52 | 22 Dec 2026 | Approval of a weekly list is PM, then Managing Partner, as the requirements say, not the reporting line with limits used for work orders. An ad hoc advance: PM asks, Managing Partner decides. | Section 7 names both steps |
| T53 | 22 Dec 2026 | One list at a time per project: the next cannot be generated until the last is finally approved. The first list starts on the first day with labour; each later one the day after the last ended, to the end of that payment week or today. | PRD: periods never overlap and never leave a gap |
| T54 | 22 Dec 2026 | Nothing is approved that would take a work order's payments above its value. "Payments" counts paid advances and advances approved but not yet paid, plus the new one. | PRD blocks on "total paid"; approved-unpaid is counted too, or two approvals in a row could pass the value |
| T55 | 22 Dec 2026 | Until the Tally import (section 9) exists, Accounts marks an advance paid by hand with date, reference and amount (not more than approved). Until RA bills (section 8) exist, recovered stays 0 and "weeks since last bill" is counted from the work order's start date. | Those sections are not built |
| T56 | 22 Dec 2026 | Final approval of a list locks the days of its period: no revision of those DLRs afterwards (`lb_attendance_days.locked_by_list_id`, there since 0004). | PRD 6, confirmation and locking, point 4 |
| T59 | 22 Dec 2026 | A list pays all approved man-days up to its period end that no approved list has paid, per work order. So labour approved, or attached to its work order, after its week was paid comes into the next list. Final approval locks only approved days. | Before this, a day confirmed after final approval was never paid |
| T57 | 22 Dec 2026 | The list PDF and Excel are made only after final approval. Vendor bank details are in them only for Accounts and the Managing Partner. A Site Engineer has no payment right at all. | PRD 7 step 4; bank visibility as elsewhere |
| T58 | 22 Dec 2026 | Test data: `v2/db/dev/labour_dummy_15_days.sql` fills 15 days of approved labour on GCB in a test schema (it refuses to run on `mis`); `remove_labour_dummy.sql` takes it out. Not a migration and not deployed. | For demonstrations |
| T59 | 23 Dec 2026 | Work order revisions built (`wo_revisions.py`). A revision is approved like a work order: up the reporting line, by the first person whose limit covers the NEW value; within the PM's own limit it takes effect at once. The requirements name the Managing Partner; decision A1 is followed instead. | A1 |
| T60 | 23 Dec 2026 | `work_orders._revision()` now returns the version in force (`current_revision_id`), never a revision being prepared. Entry, payment lists and bills therefore keep the old terms until approval. | Requirements: "until approval, the current version stays in force" |
| T61 | 23 Dec 2026 | RA bills and security deposit built (`bills.py`, `rules/bills.py`, bill PDF, `pages-bills.js`, migration 0007). Steps: QS or PM prepares and submits, PM certifies, Managing Partner approves, as the requirements say. A PM who prepares a bill still certifies it as a separate step. | Section 8 |
| T62 | 23 Dec 2026 | Daily-wage and overtime lines of a bill come from approved daily labour reports up to the period end whose entries no bill has locked. Approving the bill locks those entries (`locked_by_bill_id`), which also stops their DLR revision. A quantity the QS reduces is not carried to the next bill. | Section 8, Part A |
| T63 | 23 Dec 2026 | A draft bill is rebuilt from the work order on every save and on submit, so it picks up a revision approved meanwhile. A revision cannot be approved while a bill of that work order is submitted or certified. | Section 5 rules |
| T64 | 23 Dec 2026 | A non-final bill cannot come to less than zero: a negative quantity (correcting over-measurement) has to sit in a bill with enough other work. On a final bill the recovery cap is lifted and a negative net shows as "recoverable from the vendor". | Section 8 |
| T65 | 23 Dec 2026 | Advance recovery is allocated to paid advances oldest first and recorded per advance (`lb_bill_recoveries`), so the ledger can say which bill recovered what. | Advance ledger |
| T66 | 23 Dec 2026 | Measurement sheets are stored through the application's own file store (`storage.py`) under names starting `lb-mb-`. The hosting service caps an upload at 4 MB, not the 50 MB the requirements ask for. Excel, CSV and PDF are accepted. | Vercel request limit |
| T67 | 23 Dec 2026 | "Paid against work order value" now counts advance payments and bill payments; "weeks without a bill" counts from the last approved bill. An expired work order gets no row in a weekly payment list and no new bill until a revision extends it. A work order with an advance or a bill cannot be cancelled. | Section 5 lifecycle, section 7 |
| T68 | 23 Dec 2026 | Bill and SD release payments are recorded by hand by Accounts (a bill can be part paid) until the Tally import exists. | Section 9 not built |
| T69 | 23 Dec 2026 | A final bill always recovers all advance outstanding; a lower "recovery asked" is ignored (found in testing: the QS could lower it and close the work order with advance unrecovered). | Section 8 final bill |
| T70 | 23 Dec 2026 | A final bill does not go forward (submit, certify, approve) while an advance on the work order is waiting for approval or approved but not yet marked as paid, or while an unapproved weekly list holds a payment for it. Otherwise money paid after the last recovery never comes back. | New rule from testing, to confirm with Murali |
| T71 | 23 Dec 2026 | A bill date cannot be in the future. A bill payment or SD release payment cannot be dated before its approval. | Found in testing |
| T72 | 23 Dec 2026 | Accounts sees, with the other waiting work, what is approved and still to be paid: ad hoc advances, weekly lists with unpaid rows (one row per list), RA bills and SD releases. | Dashboard gap found in testing |
| T73 | 23 Dec 2026 | "Work done" on a bill counts all three parts (items, extra items, rate difference), the same as the gross. A final bill with a negative net shows "Vendor owes money". SD releases approved or paid count in the money committed against the work order value. | Found in testing |
| T74 | 23 Dec 2026 | Payments and Tally import built (section 9): `tally.py`, `paylog.py`, `pages-tally.js`, migration 0008. Every payment is a row of `lb_tally_payments`; what it paid is in `lb_tally_allocations`. The "paid" columns on advances, bills and SD releases stay the source for every other screen; the import writes to them. | Section 9 |
| T75 | 23 Dec 2026 | The preview keeps nothing on the server. Confirming uploads the same file again and it is read and matched afresh, so what is posted is what the data says at that moment. | No staging table needed; nothing half-imported can be left behind |
| T76 | 23 Dec 2026 | Headings are matched ignoring case and extra spaces; ledger names likewise. A date may be DD-MM-YYYY text or an Excel date cell; an amount may be a number cell or digits with up to two decimals (commas are refused, as the requirements say "digits only"). A weekly payment reference is `WP/GCB/0051-03` here; the requirements' `WP/ZPB/0051/03` form is accepted too. Limit 2,000 rows and 4 MB a file. | Excel changes what people type |
| T77 | 23 Dec 2026 | Without an MIS reference a row matches only when exactly one open payable of that vendor on that project is for exactly that amount. With a reference, a smaller amount is a part payment; a larger amount, a wrong vendor or an already paid reference goes to "Needs review". An unknown project code goes to review, not to a file error. | Section 9 step 5 |
| T78 | 23 Dec 2026 | An advance or SD release paid for less than approved is marked paid (as before). Its balance stays in the queue, marked part paid, and a later payment naming its reference tops it up (found on the test site: a Rs. 100 part payment hid Rs. 17,800 still owed). It is never matched by amount alone. A bill stays in the queue until fully paid. | Keeps the meaning "Paid" already had on advances (T55) |
| T79 | 23 Dec 2026 | An unapproved payment becomes a paid ad hoc advance on the chosen work order with `unapproved = 1`, numbered in the ADV series, and every Managing Partner is told. The next RA bill recovers it like any advance. It is not checked against the work order value: the money has already gone. | Section 9 "Needs review" |
| T80 | 23 Dec 2026 | Reversing an allocation puts the payable back to unpaid and the payment back in "Needs review". It is refused when a bill has already recovered the advance that payment paid. Rolling back an import is for the administrator only and is all or nothing. Rolled back rows can be imported again. Nothing is deleted. | Section 9 "Other rules" |
| T81 | 23 Dec 2026 | The "Mark paid" and "Record payment" buttons stay and now write to the same register (source "screen"). "Key one payment" on the Tally page is the by-hand route of the requirements and goes through the same matching. | One register of payments, whatever the route |
| T82 | 23 Dec 2026 | Who sees what: the queue, the register and the import log are for Accounts, the Managing Partner, backup approvers, viewers and the administrator (`tally.view`). Importing, resolving and reversing are for Accounts. Bank details in the queue only for Accounts and the Managing Partner. PM, QS and Site Engineers have no access. | Section 2 permission matrix |
| T83 | 23 Dec 2026 | Home screens built: `home.py`, `pages-lhome.js`, page `#/labour/home` ("Labour home", first in the menu). A person who is only a Site Engineer is taken straight to today's entry. The main dashboard, which is the page everyone lands on and is shared with procurement, is not replaced: it gets one line from the labour module (today's entry for a Site Engineer, a short summary and a link for the rest). | "Old screens must keep working" |
| T84 | 23 Dec 2026 | "This week's payment per project" is the latest weekly list of each project ending in the last ten days, whatever its status. The watch list is active work orders expiring within 30 days (or expired) and those with more than 90% of any piece rate item billed. | Home screens, section 10 watch list |
| T85 | 29 Dec 2026 | Weekly billing of daily-wage vendors built (`weekly.py`, migration 0009), on Murali's direction: a work order can be marked "billed every week from the daily labour reports". It then gets no weekly advance. Generating the week's payment list makes its bill from the approved daily-wage man-days and overtime of the period, and the list carries the bill's net payable as a row. The list has two parts, advances and weekly bills, and one total. | "Every week the bill is closed"; the list made at the end of the week must still hold every payment going out |
| T86 | 29 Dec 2026 | The weekly bill is an ordinary RA bill (numbered RAB-n, same computation, SD, TDS, recovery of advances, debits). While its list is open it is submitted, certified and approved by the list's own approvals: PM approval of the list submits and certifies it, final approval approves it. It cannot be decided on its own and is not listed a second time among things waiting. | One approval for the week, not one per vendor |
| T87 | 29 Dec 2026 | A bill of a weekly-billed work order that carries only what the daily labour reports say (no piece rate quantity, no extra item, no rate difference) needs no measurement sheet. If someone types a measured quantity into it, the sheet is required again. | The DLR is the measurement of daily-wage labour |
| T88 | 29 Dec 2026 | A bill row's amount is the bill's net payable, read live from the bill while the list is open; it is changed in the bill (reduce a quantity with a remark, add a debit), never on the row. The row can be put on hold. A held bill is not approved with the list: it becomes a loose draft and next week's list takes it up again, with the same labour. | Managing Partner holds rows (section 7) |
| T89 | 29 Dec 2026 | After final approval a weekly bill is paid as a bill: it is in the payables queue under its bill number and is matched by the Tally import like any bill. No advance is created for it. | One payment register |
| T90 | 29 Dec 2026 | A weekly-billed work order is left out of the advance rows entirely, piece rate man-days included: the flag is meant for daily-wage vendors. Ad hoc advances to such a vendor still work and the week's bill recovers them. The flag is set on the draft or switched by the PM on an active work order; it needs a manpower item and takes effect from the next list. | Keeps one rule per work order |
| T91 | 29 Dec 2026 | A weekly payment list with nothing to pay is no longer created (found on the test site: an empty list for a week with no labour blocked every later list). The proposed period now runs on past weeks in which nobody entered labour, to the end of the first week that has some. | Found in testing |
| T92 | 29 Dec 2026 | "Week by week" on the work order page: one line per payment week with man-days, daily-wage man-days, overtime, the bills and advances of the week, paid and still to pay. A bill sits in the week its period ends, an advance in the week of its list. For every work order, not only weekly-billed ones. | Murali, 29 Dec |
| T93 | 29 Dec 2026 | When someone other than the Site Engineer revises his entry and the revision is approved, the engineer is told. | Found in testing |
| T94 | 29 Dec 2026 | Every bill shows "Attendance behind this bill": the approved daily labour reports its daily-wage and overtime lines come from, one row per date and category with full-day and half-day workers, man-days, overtime, what they were used for, who entered and who confirmed, and a total per category. Each date opens that day's DLR. It is kept with the bill after approval (the entries the bill locked) and printed on the bill PDF. If the bill is for less than the reports show, the screen says so. | Murali, 29 Dec: "how do I know the backup for these quantities" |
| T95 | 29 Dec 2026 | Murali's review of 29 Dec, built: (1) "Engineers yet to enter today" on the labour home opens the status board of the project and day, or points at the table below when several projects are behind; (2) the work order page has one "Payments made" list, oldest first, with a running total; (3) and a money summary at the top (value, billed, paid, advance outstanding, still to pay, SD held) whose cards jump to the section concerned; (4) a row in any advance or SD release table opens the item in full with the position of its work order, and the decision buttons are there too. | Review on the test site |
| T96 | 29 Dec 2026 | An approved weekly list says how far it is paid: "n of m paid", cancelled rows, amount still to pay, and "Paid in full" when nothing is left. The Managing Partner's home shows what is approved and unpaid in four age bands with the oldest items, and the payments cancelled in the last 30 days with their reasons. | "How do I know if all 50 payments were made?" |
| T97 | 29 Dec 2026 | Accounts or the Managing Partner can cancel an approved payment that will not be made (a weekly list row or an ad hoc advance), or the unpaid balance of one paid in part, with a reason. Nothing is deleted: it is kept as rejected (or paid, for the part paid) with who, when and why (migration 0010), shown on the list, the work order and the Managing Partner's home. The Managing Partner, the project's PM and QS and whoever asked are told. A cancelled payment leaves the payables queue, no longer counts against the work order value and no longer holds up a final bill. The man-days behind a cancelled weekly advance are not put into a later list: they stay counted as that week's. | Murali: "Accounts also can cancel with a reason; I should be able to see the reason" |
| T98 | 29 Dec 2026 | More filters on the list pages (project, vendor, work order, work head, type, payment state, age, period, GST, trade, billing method, validity), and the chosen filters are kept for the browser tab. This needed one additive option in the shared `listTable` (`filterKey`); a table that does not pass it behaves as before. | Review on the test site |
| T6 | 20 Dec 2026 | Migration files are written for Postgres and applied to SQLite for tests by `labour/schema.py`, which skips `pg-only` blocks and handles `ADD/DROP COLUMN IF [NOT] EXISTS`. Each file refuses to run in a schema that has no `sites` and `members` tables. | One set of files for live and tests; a script can never create the tables in the wrong schema |

### Open points

| # | Question | Assumed until told otherwise |
|---|---|---|
| A1.2 | Is the work order limit the same as the material PO limit? | Separate, and empty by default |
| A1.4 | Is "take over by anyone above" enough, or is date-range delegation to Lokesh and Vijay Bhaskar needed? | Take-over only |
| A1.5 | Does routing start above the PM when the PM submits? | Routing starts from whoever submits (built this way) |
| N1a | Work order number format | `CIF/WO/014` |
| V1 | Vercel plan and its cron limits; which scheduler calls the timed notices (section 8) | Nothing scheduled until decided |
| Q1 | Should a boss higher up need the same explicit "take over" to decide a revision (today anyone up the line can approve it at once; the nearest boss is told)? | As built |
| Q2 | What should blocking a vendor stop: daily entry on its active work orders too? | Only new work orders and approvals |
| Q3 | What should "On hold" stop besides new work orders and approvals (daily entry continues today)? | As built |
| Q4 | Several work orders to one vendor under one work head, each inside the PM's limit: warn (today) or count them together against the limit? | Warn only |
| Q5 | One pending revision per project-day, and R1/R2 shared by all engineers of the day | As in the PRD |
| W1 | Is there a fixed weekly day off, so it is not flagged as a missing DLR? | No: every day counts (T41) |
| P1 | **Parked by Murali on 29 Dec 2026, to be taken up later: the Tally import must not add work for Accounts.** (a) Read Tally's own export (payment register or day book, filtered in Tally by project and dates) as it comes, without rearranging it into the eight template columns; a sample export from Accounts is needed to map it. (b) Choose the project once at upload instead of a Project Code on every row. (c) Match more without an MIS reference: find a reference typed in the narration; among items of the same amount pay the oldest; when one payment equals the total of several unpaid items of the vendor, split it across them; leave only the unclear ones for review. (d) Decide whether the Managing Director may import as well as Accounts. | Import works as built (T74 to T82): template columns, reference preferred, strict matching |
