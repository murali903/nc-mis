-- Rollback of labour module migration 0007.
--
-- Removes exactly what 0007_labour_bills.sql added: the six bill and security deposit tables and the five
-- columns on lb_wo_revisions. Every RA bill, measurement sheet record and SD release recorded since is lost,
-- and entries that a bill had locked are unlocked. Advances keep their paid amounts, but what bills had
-- recovered from them is set back to zero. Work orders, attendance and payment lists are untouched.
--
-- BEFORE RUNNING: SET search_path TO <schema>; as for the migration itself.

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('sites') IS NULL OR to_regclass('members') IS NULL THEN
    RAISE EXCEPTION 'Wrong schema: no "sites" and "members" tables here. Run SET search_path TO <schema>; first.';
  END IF;
  IF to_regclass('lb_attendance_entries') IS NOT NULL THEN
    UPDATE lb_attendance_entries SET locked_by_bill_id = NULL WHERE locked_by_bill_id IS NOT NULL;
  END IF;
  IF to_regclass('lb_advances') IS NOT NULL THEN
    UPDATE lb_advances SET recovered_amount = 0 WHERE recovered_amount <> 0;
  END IF;
END $$;
-- pg-only:end

DROP TABLE IF EXISTS lb_sd_releases;
DROP TABLE IF EXISTS lb_bill_sheets;
DROP TABLE IF EXISTS lb_bill_recoveries;
DROP TABLE IF EXISTS lb_bill_debits;
DROP TABLE IF EXISTS lb_bill_lines;
DROP TABLE IF EXISTS lb_bills;

ALTER TABLE lb_wo_revisions DROP COLUMN IF EXISTS last_remarks;
ALTER TABLE lb_wo_revisions DROP COLUMN IF EXISTS submitted_at;
ALTER TABLE lb_wo_revisions DROP COLUMN IF EXISTS submitted_by;
ALTER TABLE lb_wo_revisions DROP COLUMN IF EXISTS created_by;
ALTER TABLE lb_wo_revisions DROP COLUMN IF EXISTS waiting_on;

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('lb_schema_migrations') IS NOT NULL THEN
    DELETE FROM lb_schema_migrations WHERE version = 7;
  END IF;
END $$;
-- pg-only:end
-- sqlite-only:begin
DELETE FROM lb_schema_migrations WHERE version = 7;
-- sqlite-only:end
