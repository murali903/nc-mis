-- Rollback of labour module migration 0004.
--
-- Removes exactly what 0004_labour_attendance.sql added: the five attendance tables. Every daily
-- labour entry and DLR recorded since is lost; work orders and everything the existing application
-- uses are untouched.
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

DROP TABLE IF EXISTS lb_engineer_absences;
DROP TABLE IF EXISTS lb_attendance_revisions;
DROP TABLE IF EXISTS lb_attendance_lines;
DROP TABLE IF EXISTS lb_attendance_entries;
DROP TABLE IF EXISTS lb_attendance_days;

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('lb_schema_migrations') IS NOT NULL THEN
    DELETE FROM lb_schema_migrations WHERE version = 4;
  END IF;
END $$;
-- pg-only:end
-- sqlite-only:begin
DELETE FROM lb_schema_migrations WHERE version = 4;
-- sqlite-only:end
