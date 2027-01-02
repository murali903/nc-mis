-- Rollback of labour module migration 0009.
--
-- Removes exactly what 0009_labour_weekly_billing.sql added: the three columns. Work orders go back to getting a
-- weekly advance. Bills already made stay as ordinary RA bills, and rows of weekly payment lists that stood for a
-- bill stay as rows, without the link to their bill.
--
-- BEFORE RUNNING: SET search_path TO <schema>; as for the migration itself.

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('sites') IS NULL OR to_regclass('members') IS NULL THEN
    RAISE EXCEPTION 'Wrong schema: no "sites" and "members" tables here. Run SET search_path TO <schema>; first.';
  END IF;
END $$;
-- pg-only:end

ALTER TABLE lb_bills DROP COLUMN IF EXISTS list_id;
ALTER TABLE lb_payment_rows DROP COLUMN IF EXISTS bill_id;
ALTER TABLE lb_work_orders DROP COLUMN IF EXISTS weekly_billing;

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('lb_schema_migrations') IS NOT NULL THEN
    DELETE FROM lb_schema_migrations WHERE version = 9;
  END IF;
END $$;
-- pg-only:end
-- sqlite-only:begin
DELETE FROM lb_schema_migrations WHERE version = 9;
-- sqlite-only:end
