-- Rollback of labour module migration 0008.
--
-- Removes exactly what 0008_labour_tally.sql added: the three Tally import tables and the "unapproved" column on
-- lb_advances. The register of payments, the import log and the record of which payment paid what are lost.
-- What was marked as paid stays marked as paid (that is kept on the advances, bills and SD releases themselves),
-- and an unapproved payment that Accounts recorded stays as a paid ad hoc advance, without its flag.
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

DROP TABLE IF EXISTS lb_tally_allocations;
DROP TABLE IF EXISTS lb_tally_payments;
DROP TABLE IF EXISTS lb_tally_imports;

ALTER TABLE lb_advances DROP COLUMN IF EXISTS unapproved;

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('lb_schema_migrations') IS NOT NULL THEN
    DELETE FROM lb_schema_migrations WHERE version = 8;
  END IF;
END $$;
-- pg-only:end
-- sqlite-only:begin
DELETE FROM lb_schema_migrations WHERE version = 8;
-- sqlite-only:end
