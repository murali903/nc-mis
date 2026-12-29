-- Rollback of labour module migration 0010.
--
-- Removes exactly what 0010_labour_cancel_payment.sql added: the three columns on lb_advances. A payment that was
-- cancelled stays out of the payables queue (it is kept as rejected, or as paid for the part that was paid), but who
-- cancelled it, when and why is lost.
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

ALTER TABLE lb_advances DROP COLUMN IF EXISTS cancel_reason;
ALTER TABLE lb_advances DROP COLUMN IF EXISTS cancelled_at;
ALTER TABLE lb_advances DROP COLUMN IF EXISTS cancelled_by;

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('lb_schema_migrations') IS NOT NULL THEN
    DELETE FROM lb_schema_migrations WHERE version = 10;
  END IF;
END $$;
-- pg-only:end
-- sqlite-only:begin
DELETE FROM lb_schema_migrations WHERE version = 10;
-- sqlite-only:end
