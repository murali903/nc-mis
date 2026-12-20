-- Rollback of labour module migration 0002.
--
-- Removes exactly what 0002_labour_masters.sql added: the five master tables, the module's rows
-- in "settings" (keys starting "labour.") and its vendor-code counter. Work heads, sub-heads,
-- labour vendors and categories entered since are lost; nothing the existing application uses is
-- touched.
--
-- Run later rollbacks (0004, 0003) first if those migrations were applied.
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

DROP TABLE IF EXISTS lb_vendors;
DROP TABLE IF EXISTS lb_labour_categories;
DROP TABLE IF EXISTS lb_sub_heads;
DROP TABLE IF EXISTS lb_work_heads;
DROP TABLE IF EXISTS lb_work_head_names;

DELETE FROM settings WHERE key LIKE 'labour.%';
DELETE FROM counters WHERE key LIKE 'lb:vendor:%';

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('lb_schema_migrations') IS NOT NULL THEN
    DELETE FROM lb_schema_migrations WHERE version = 2;
  END IF;
END $$;
-- pg-only:end
-- sqlite-only:begin
DELETE FROM lb_schema_migrations WHERE version = 2;
-- sqlite-only:end
