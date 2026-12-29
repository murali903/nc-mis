-- Labour module migration 0009: weekly billing of daily-wage vendors from the daily labour reports.
--
-- Adds three columns, all on the labour module's own tables:
--   lb_work_orders.weekly_billing   1 when the work order is billed every week from the DLR instead of getting a weekly advance (default 0)
--   lb_payment_rows.bill_id         the weekly bill a row of the weekly payment list stands for (empty for an advance row)
--   lb_bills.list_id                the weekly payment list a bill was made with and is approved with (empty for a bill raised by hand)
--
-- Additive only. Safe to run twice. Undo with 0009_labour_weekly_billing.rollback.sql.
-- Needs 0001 to 0008 to have been run first.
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
  IF to_regclass('lb_tally_payments') IS NULL THEN
    RAISE EXCEPTION 'Run 0001 to 0008 first.';
  END IF;
END $$;
-- pg-only:end

ALTER TABLE lb_work_orders ADD COLUMN IF NOT EXISTS weekly_billing INTEGER NOT NULL DEFAULT 0;
ALTER TABLE lb_payment_rows ADD COLUMN IF NOT EXISTS bill_id TEXT;
ALTER TABLE lb_bills ADD COLUMN IF NOT EXISTS list_id TEXT;

INSERT INTO lb_schema_migrations (version, name, applied_at)
SELECT 9, '0009_labour_weekly_billing', CURRENT_TIMESTAMP
WHERE NOT EXISTS (SELECT 1 FROM lb_schema_migrations WHERE version = 9);
