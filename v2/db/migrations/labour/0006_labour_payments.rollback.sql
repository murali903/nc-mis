-- Rollback of labour module migration 0006.
--
-- Removes exactly what 0006_labour_payments.sql added: the three payment tables. Every weekly payment
-- list and advance recorded since is lost. Days that an approved list had locked are unlocked.
-- Work orders, attendance and everything the existing application uses are untouched.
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

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('lb_attendance_days') IS NOT NULL THEN
    UPDATE lb_attendance_days SET locked_by_list_id = NULL WHERE locked_by_list_id IS NOT NULL;
  END IF;
END $$;
-- pg-only:end

DROP TABLE IF EXISTS lb_advances;
DROP TABLE IF EXISTS lb_payment_rows;
DROP TABLE IF EXISTS lb_payment_lists;

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('lb_schema_migrations') IS NOT NULL THEN
    DELETE FROM lb_schema_migrations WHERE version = 6;
  END IF;
END $$;
-- pg-only:end
-- sqlite-only:begin
DELETE FROM lb_schema_migrations WHERE version = 6;
-- sqlite-only:end
