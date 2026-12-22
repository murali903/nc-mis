-- Rollback of labour module migration 0005.
--
-- Removes exactly what 0005_labour_hours_and_trades.sql added: the hours_per_day column (the 8 or 12 hours
-- recorded on manpower items is lost) and those standard trades that no project has used as a work head.
-- A standard trade already used as a work head stays. Everything else is untouched.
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

ALTER TABLE lb_wo_items DROP COLUMN IF EXISTS hours_per_day;

DELETE FROM lb_work_head_names
WHERE id LIKE 'wn-%' AND NOT EXISTS (SELECT 1 FROM lb_work_heads h WHERE h.name_id = lb_work_head_names.id);

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('lb_schema_migrations') IS NOT NULL THEN
    DELETE FROM lb_schema_migrations WHERE version = 5;
  END IF;
END $$;
-- pg-only:end
-- sqlite-only:begin
DELETE FROM lb_schema_migrations WHERE version = 5;
-- sqlite-only:end
