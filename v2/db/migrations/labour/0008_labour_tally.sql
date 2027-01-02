-- Labour module migration 0008: payments and the Tally import (requirements section 9).
--
-- Adds:
--   one column on lb_advances: unapproved (1 when Accounts recorded a payment nobody had approved; default 0)
--   lb_tally_imports      one row per import: the file, who, when, how many rows matched, went to review or were ignored
--   lb_tally_payments     one row per payment made to a labour vendor, from an import or keyed on a screen
--   lb_tally_allocations  which payable each payment paid (a weekly payment or advance, an RA bill, an SD release) and how much;
--                         a wrong allocation is never deleted, it is marked reversed
--
-- Additive only. Safe to run twice. Undo with 0008_labour_tally.rollback.sql.
-- Needs 0001 to 0007 to have been run first.
--
-- BEFORE RUNNING: choose the schema in the same run, for example
--     SET search_path TO mis_dev;      (test)
--     SET search_path TO mis;          (live)

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('sites') IS NULL OR to_regclass('members') IS NULL THEN
    RAISE EXCEPTION 'Wrong schema: no "sites" and "members" tables here. Run SET search_path TO <schema>; first.';
  END IF;
  IF to_regclass('lb_bills') IS NULL THEN
    RAISE EXCEPTION 'Run 0001 to 0007 first.';
  END IF;
END $$;
-- pg-only:end

ALTER TABLE lb_advances ADD COLUMN IF NOT EXISTS unapproved INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS lb_tally_imports (
  id               TEXT PRIMARY KEY,
  company_id       TEXT NOT NULL REFERENCES companies(id),
  source           TEXT NOT NULL DEFAULT 'file' CHECK (source IN ('file', 'manual')),
  filename         TEXT,
  row_count        INTEGER NOT NULL DEFAULT 0,
  rows_matched     INTEGER NOT NULL DEFAULT 0,
  rows_review      INTEGER NOT NULL DEFAULT 0,
  rows_ignored     INTEGER NOT NULL DEFAULT 0,
  rows_duplicate   INTEGER NOT NULL DEFAULT 0,
  ignored_rows     TEXT,
  status           TEXT NOT NULL DEFAULT 'posted' CHECK (status IN ('posted', 'rolled_back')),
  imported_by      TEXT NOT NULL REFERENCES members(id),
  imported_at      TEXT NOT NULL,
  rolled_back_by   TEXT REFERENCES members(id),
  rolled_back_at   TEXT,
  rollback_reason  TEXT
);
CREATE INDEX IF NOT EXISTS ix_lb_tally_imports_company ON lb_tally_imports (company_id, imported_at);

CREATE TABLE IF NOT EXISTS lb_tally_payments (
  id              TEXT PRIMARY KEY,
  company_id      TEXT NOT NULL REFERENCES companies(id),
  import_id       TEXT REFERENCES lb_tally_imports(id),
  source          TEXT NOT NULL DEFAULT 'import' CHECK (source IN ('import', 'manual', 'screen')),
  row_no          INTEGER,
  pay_date        TEXT NOT NULL,
  voucher_no      TEXT,
  ledger_name     TEXT,
  amount          NUMERIC(14,2) NOT NULL CHECK (amount > 0),
  project_code    TEXT,
  site_id         TEXT REFERENCES sites(id),
  vendor_id       TEXT NOT NULL REFERENCES lb_vendors(id),
  mis_reference   TEXT,
  bank_reference  TEXT,
  narration       TEXT,
  status          TEXT NOT NULL DEFAULT 'review' CHECK (status IN ('matched', 'review', 'not_labour', 'rolled_back')),
  review_note     TEXT,
  created_by      TEXT NOT NULL REFERENCES members(id),
  created_at      TEXT NOT NULL,
  resolved_by     TEXT REFERENCES members(id),
  resolved_at     TEXT
);
CREATE INDEX IF NOT EXISTS ix_lb_tally_payments_voucher ON lb_tally_payments (company_id, voucher_no, pay_date);
CREATE INDEX IF NOT EXISTS ix_lb_tally_payments_vendor ON lb_tally_payments (vendor_id, status);
CREATE INDEX IF NOT EXISTS ix_lb_tally_payments_import ON lb_tally_payments (import_id);

CREATE TABLE IF NOT EXISTS lb_tally_allocations (
  id              TEXT PRIMARY KEY,
  payment_id      TEXT NOT NULL REFERENCES lb_tally_payments(id),
  kind            TEXT NOT NULL CHECK (kind IN ('advance', 'bill', 'sd_release')),
  target_id       TEXT NOT NULL,
  amount          NUMERIC(14,2) NOT NULL CHECK (amount > 0),
  created_by      TEXT NOT NULL REFERENCES members(id),
  created_at      TEXT NOT NULL,
  reversed_by     TEXT REFERENCES members(id),
  reversed_at     TEXT,
  reverse_reason  TEXT
);
CREATE INDEX IF NOT EXISTS ix_lb_tally_allocations_payment ON lb_tally_allocations (payment_id);
CREATE INDEX IF NOT EXISTS ix_lb_tally_allocations_target ON lb_tally_allocations (kind, target_id);

-- pg-only:begin
ALTER TABLE lb_tally_imports ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_tally_payments ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_tally_allocations ENABLE ROW LEVEL SECURITY;
-- pg-only:end

INSERT INTO lb_schema_migrations (version, name, applied_at)
SELECT 8, '0008_labour_tally', CURRENT_TIMESTAMP
WHERE NOT EXISTS (SELECT 1 FROM lb_schema_migrations WHERE version = 8);
