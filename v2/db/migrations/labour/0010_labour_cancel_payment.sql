-- Labour module migration 0010: cancelling an approved payment that will not be made.
--
-- Adds three columns on lb_advances (the labour module's own table): who cancelled an approved, unpaid payment, when, and why.
--   cancelled_by, cancelled_at, cancel_reason      all empty unless the payment was cancelled
--
-- Additive only. Safe to run twice. Undo with 0010_labour_cancel_payment.rollback.sql.
-- Needs 0001 to 0009 to have been run first.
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
    RAISE EXCEPTION 'Run 0001 to 0009 first.';
  END IF;
END $$;
-- pg-only:end

ALTER TABLE lb_advances ADD COLUMN IF NOT EXISTS cancelled_by TEXT;
ALTER TABLE lb_advances ADD COLUMN IF NOT EXISTS cancelled_at TEXT;
ALTER TABLE lb_advances ADD COLUMN IF NOT EXISTS cancel_reason TEXT;

INSERT INTO lb_schema_migrations (version, name, applied_at)
SELECT 10, '0010_labour_cancel_payment', CURRENT_TIMESTAMP
WHERE NOT EXISTS (SELECT 1 FROM lb_schema_migrations WHERE version = 10);
