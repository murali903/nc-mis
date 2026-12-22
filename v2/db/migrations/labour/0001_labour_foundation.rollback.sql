-- Rollback of labour module migration 0001.
--
-- Removes exactly what 0001_labour_foundation.sql added: the three labour tables,
-- the four columns on "sites" and the migration record. Any labour team
-- assignments, head-office roles and limits entered since are lost; nothing that
-- the existing application uses is touched.
--
-- Run later rollbacks (0004, 0003, 0002) first if those migrations were applied.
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

DROP TABLE IF EXISTS lb_member_limits;
DROP TABLE IF EXISTS lb_global_roles;
DROP TABLE IF EXISTS lb_project_members;

ALTER TABLE sites DROP COLUMN IF EXISTS project_status;
ALTER TABLE sites DROP COLUMN IF EXISTS tally_cost_centre;
ALTER TABLE sites DROP COLUMN IF EXISTS start_date;
ALTER TABLE sites DROP COLUMN IF EXISTS client;

DROP TABLE IF EXISTS lb_schema_migrations;
