-- Rollback of labour module migration 0003.
--
-- Removes exactly what 0003_labour_work_orders.sql added: the four work order tables, the work
-- order number counters, and the history and comments the module
-- wrote about work orders in the shared "timeline" and "comments" tables. Every work order entered
-- since is lost; nothing the existing application uses is touched.
--
-- Run the 0004 rollback first if that migration was applied.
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

DROP TABLE IF EXISTS lb_wo_engineers;
DROP TABLE IF EXISTS lb_wo_items;
DROP TABLE IF EXISTS lb_wo_revisions;
DROP TABLE IF EXISTS lb_work_orders;

DELETE FROM counters WHERE key LIKE 'lb:wo:%';
DELETE FROM timeline WHERE entity_type = 'lb_wo';
DELETE FROM comments WHERE entity_type = 'lb_wo';

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('lb_schema_migrations') IS NOT NULL THEN
    DELETE FROM lb_schema_migrations WHERE version = 3;
  END IF;
END $$;
-- pg-only:end
-- sqlite-only:begin
DELETE FROM lb_schema_migrations WHERE version = 3;
-- sqlite-only:end
