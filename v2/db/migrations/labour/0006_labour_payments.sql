-- Labour module migration 0006: weekly payment lists and advances (requirements section 7).
--
-- Adds:
--   lb_payment_lists   one weekly payment list of a project: its period, number and approval steps
--   lb_payment_rows    one row per work order in a list: man-days, recommended and actual amount, hold
--   lb_advances        every advance against a work order: type 1 from a weekly list, type 2 ad hoc;
--                      what was approved, what was paid and (from RA bills, later) what was recovered
--
-- Additive only. Safe to run twice. Undo with 0006_labour_payments.rollback.sql.
-- Needs 0001 to 0005 to have been run first.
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
  IF to_regclass('lb_attendance_days') IS NULL THEN
    RAISE EXCEPTION 'Run 0001 to 0005 first.';
  END IF;
END $$;
-- pg-only:end

CREATE TABLE IF NOT EXISTS lb_payment_lists (
  id              TEXT PRIMARY KEY,
  company_id      TEXT NOT NULL REFERENCES companies(id),
  site_id         TEXT NOT NULL REFERENCES sites(id),
  number          TEXT NOT NULL,
  period_from     TEXT NOT NULL,
  period_to       TEXT NOT NULL,
  working_days    INTEGER NOT NULL,
  status          TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'pm_approved', 'approved')),
  created_by      TEXT NOT NULL REFERENCES members(id),
  created_at      TEXT NOT NULL,
  pm_approved_by  TEXT REFERENCES members(id),
  pm_approved_at  TEXT,
  approved_by     TEXT REFERENCES members(id),
  approved_at     TEXT,
  last_remarks    TEXT,
  updated_at      TEXT NOT NULL,
  UNIQUE (company_id, number),
  UNIQUE (site_id, period_from)
);
CREATE INDEX IF NOT EXISTS ix_lb_payment_lists_site ON lb_payment_lists (site_id, period_to);

CREATE TABLE IF NOT EXISTS lb_payment_rows (
  id                   TEXT PRIMARY KEY,
  list_id              TEXT NOT NULL REFERENCES lb_payment_lists(id),
  line_no              INTEGER NOT NULL,
  wo_id                TEXT NOT NULL REFERENCES lb_work_orders(id),
  vendor_id            TEXT NOT NULL REFERENCES lb_vendors(id),
  man_days             NUMERIC(10,2) NOT NULL DEFAULT 0,
  persons              NUMERIC(10,2) NOT NULL DEFAULT 0,
  rate_per_person      NUMERIC(14,2) NOT NULL DEFAULT 0,
  recommended_amount   NUMERIC(14,2) NOT NULL DEFAULT 0,
  actual_amount        NUMERIC(14,2) NOT NULL DEFAULT 0,
  remarks              TEXT,
  hold                 INTEGER NOT NULL DEFAULT 0,
  hold_reason          TEXT,
  payment_ref          TEXT,
  advance_id           TEXT,
  UNIQUE (list_id, wo_id)
);

CREATE TABLE IF NOT EXISTS lb_advances (
  id                TEXT PRIMARY KEY,
  company_id        TEXT NOT NULL REFERENCES companies(id),
  site_id           TEXT NOT NULL REFERENCES sites(id),
  wo_id             TEXT NOT NULL REFERENCES lb_work_orders(id),
  vendor_id         TEXT NOT NULL REFERENCES lb_vendors(id),
  kind              INTEGER NOT NULL CHECK (kind IN (1, 2)),
  reference         TEXT NOT NULL,
  list_id           TEXT REFERENCES lb_payment_lists(id),
  reason            TEXT,
  needed_by         TEXT,
  amount            NUMERIC(14,2) NOT NULL CHECK (amount > 0),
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
  recovered_amount  NUMERIC(14,2) NOT NULL DEFAULT 0,
  UNIQUE (company_id, reference)
);
CREATE INDEX IF NOT EXISTS ix_lb_advances_wo ON lb_advances (wo_id);
CREATE INDEX IF NOT EXISTS ix_lb_advances_status ON lb_advances (company_id, status);

-- pg-only:begin
ALTER TABLE lb_payment_lists ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_payment_rows ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_advances ENABLE ROW LEVEL SECURITY;
-- pg-only:end

INSERT INTO lb_schema_migrations (version, name, applied_at)
SELECT 6, '0006_labour_payments', CURRENT_TIMESTAMP
WHERE NOT EXISTS (SELECT 1 FROM lb_schema_migrations WHERE version = 6);
