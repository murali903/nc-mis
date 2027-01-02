-- Labour module migration 0007: work order revisions, RA bills and security deposit (requirements sections 5 and 8).
--
-- Adds:
--   five columns on lb_wo_revisions, so a revision of an active work order can wait on an approver
--       (waiting_on, created_by, submitted_by, submitted_at, last_remarks)
--   lb_bills            one RA bill of a work order: period, computation, approval steps, payment
--   lb_bill_lines       its lines: Part A work order items, Part B extra items, Part C rate difference
--   lb_bill_debits      its debit recoveries (wastage, tools, rework, penalty, other)
--   lb_bill_recoveries  which advance each bill recovered, and how much (written when the bill is approved)
--   lb_bill_sheets      the measurement book: every version of every sheet attached to a bill
--   lb_sd_releases      releases of security deposit held on a work order
--
-- Additive only. Safe to run twice. Undo with 0007_labour_bills.rollback.sql.
-- Needs 0001 to 0006 to have been run first.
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
  IF to_regclass('lb_advances') IS NULL THEN
    RAISE EXCEPTION 'Run 0001 to 0006 first.';
  END IF;
END $$;
-- pg-only:end

ALTER TABLE lb_wo_revisions ADD COLUMN IF NOT EXISTS waiting_on TEXT;
ALTER TABLE lb_wo_revisions ADD COLUMN IF NOT EXISTS created_by TEXT;
ALTER TABLE lb_wo_revisions ADD COLUMN IF NOT EXISTS submitted_by TEXT;
ALTER TABLE lb_wo_revisions ADD COLUMN IF NOT EXISTS submitted_at TEXT;
ALTER TABLE lb_wo_revisions ADD COLUMN IF NOT EXISTS last_remarks TEXT;

CREATE TABLE IF NOT EXISTS lb_bills (
  id                  TEXT PRIMARY KEY,
  company_id          TEXT NOT NULL REFERENCES companies(id),
  site_id             TEXT NOT NULL REFERENCES sites(id),
  wo_id               TEXT NOT NULL REFERENCES lb_work_orders(id),
  vendor_id           TEXT NOT NULL REFERENCES lb_vendors(id),
  seq                 INTEGER NOT NULL,
  number              TEXT NOT NULL,
  doc_date            TEXT NOT NULL,
  period_from         TEXT NOT NULL,
  period_to           TEXT NOT NULL,
  vendor_invoice_no   TEXT,
  vendor_invoice_date TEXT,
  is_final            INTEGER NOT NULL DEFAULT 0,
  remarks             TEXT,
  status              TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'certified', 'approved')),
  wo_revision_id      TEXT,
  sd_pct              NUMERIC(5,2) NOT NULL DEFAULT 0,
  gst_rate            NUMERIC(5,2) NOT NULL DEFAULT 0,
  tds_rate            NUMERIC(5,2) NOT NULL DEFAULT 0,
  gross_amount        NUMERIC(14,2) NOT NULL DEFAULT 0,
  gst_amount          NUMERIC(14,2) NOT NULL DEFAULT 0,
  sd_amount           NUMERIC(14,2) NOT NULL DEFAULT 0,
  tds_amount          NUMERIC(14,2) NOT NULL DEFAULT 0,
  recovery_asked      NUMERIC(14,2),
  recovery_amount     NUMERIC(14,2) NOT NULL DEFAULT 0,
  debit_amount        NUMERIC(14,2) NOT NULL DEFAULT 0,
  net_payable         NUMERIC(14,2) NOT NULL DEFAULT 0,
  created_by          TEXT NOT NULL REFERENCES members(id),
  created_at          TEXT NOT NULL,
  submitted_by        TEXT REFERENCES members(id),
  submitted_at        TEXT,
  certified_by        TEXT REFERENCES members(id),
  certified_at        TEXT,
  approved_by         TEXT REFERENCES members(id),
  approved_at         TEXT,
  last_remarks        TEXT,
  paid_amount         NUMERIC(14,2) NOT NULL DEFAULT 0,
  pay_date            TEXT,
  pay_ref             TEXT,
  pay_marked_by       TEXT REFERENCES members(id),
  pay_marked_at       TEXT,
  updated_at          TEXT NOT NULL,
  UNIQUE (wo_id, seq)
);
CREATE INDEX IF NOT EXISTS ix_lb_bills_site ON lb_bills (site_id, status);

CREATE TABLE IF NOT EXISTS lb_bill_lines (
  id                  TEXT PRIMARY KEY,
  bill_id             TEXT NOT NULL REFERENCES lb_bills(id),
  part                TEXT NOT NULL CHECK (part IN ('a', 'b', 'c')),
  line_no             INTEGER NOT NULL,
  basis               TEXT,
  sub_head_id         TEXT,
  labour_category_id  TEXT,
  description         TEXT NOT NULL,
  unit                TEXT,
  quantity            NUMERIC(14,3) NOT NULL DEFAULT 0,
  quantity_available  NUMERIC(14,3),
  rate                NUMERIC(14,2) NOT NULL DEFAULT 0,
  amount              NUMERIC(14,2) NOT NULL DEFAULT 0,
  note                TEXT,
  from_revision_id    TEXT
);
CREATE INDEX IF NOT EXISTS ix_lb_bill_lines_bill ON lb_bill_lines (bill_id);

CREATE TABLE IF NOT EXISTS lb_bill_debits (
  id        TEXT PRIMARY KEY,
  bill_id   TEXT NOT NULL REFERENCES lb_bills(id),
  line_no   INTEGER NOT NULL,
  category  TEXT NOT NULL CHECK (category IN ('material_wastage', 'tools_and_tackle', 'rework', 'penalty', 'other')),
  amount    NUMERIC(14,2) NOT NULL CHECK (amount > 0),
  note      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lb_bill_recoveries (
  id          TEXT PRIMARY KEY,
  bill_id     TEXT NOT NULL REFERENCES lb_bills(id),
  advance_id  TEXT NOT NULL REFERENCES lb_advances(id),
  amount      NUMERIC(14,2) NOT NULL CHECK (amount > 0)
);
CREATE INDEX IF NOT EXISTS ix_lb_bill_recoveries_advance ON lb_bill_recoveries (advance_id);

CREATE TABLE IF NOT EXISTS lb_bill_sheets (
  id           TEXT PRIMARY KEY,
  bill_id      TEXT NOT NULL REFERENCES lb_bills(id),
  title        TEXT NOT NULL,
  version      INTEGER NOT NULL,
  filename     TEXT NOT NULL,
  stored_name  TEXT NOT NULL,
  size_bytes   INTEGER NOT NULL,
  uploaded_by  TEXT NOT NULL REFERENCES members(id),
  uploaded_at  TEXT NOT NULL,
  UNIQUE (bill_id, title, version)
);

CREATE TABLE IF NOT EXISTS lb_sd_releases (
  id                TEXT PRIMARY KEY,
  company_id        TEXT NOT NULL REFERENCES companies(id),
  site_id           TEXT NOT NULL REFERENCES sites(id),
  wo_id             TEXT NOT NULL REFERENCES lb_work_orders(id),
  vendor_id         TEXT NOT NULL REFERENCES lb_vendors(id),
  reference         TEXT NOT NULL,
  amount            NUMERIC(14,2) NOT NULL CHECK (amount > 0),
  reason            TEXT NOT NULL,
  status            TEXT NOT NULL DEFAULT 'requested' CHECK (status IN ('requested', 'approved', 'rejected', 'paid')),
  requested_by      TEXT NOT NULL REFERENCES members(id),
  requested_at      TEXT NOT NULL,
  decided_by        TEXT REFERENCES members(id),
  decided_at        TEXT,
  decision_remarks  TEXT,
  paid_amount       NUMERIC(14,2),
  pay_date          TEXT,
  pay_ref           TEXT,
  pay_marked_by     TEXT REFERENCES members(id),
  pay_marked_at     TEXT,
  UNIQUE (company_id, reference)
);
CREATE INDEX IF NOT EXISTS ix_lb_sd_releases_wo ON lb_sd_releases (wo_id);

-- pg-only:begin
ALTER TABLE lb_bills ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_bill_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_bill_debits ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_bill_recoveries ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_bill_sheets ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_sd_releases ENABLE ROW LEVEL SECURITY;
-- pg-only:end

INSERT INTO lb_schema_migrations (version, name, applied_at)
SELECT 7, '0007_labour_bills', CURRENT_TIMESTAMP
WHERE NOT EXISTS (SELECT 1 FROM lb_schema_migrations WHERE version = 7);
