-- Removes the test data that labour_dummy_15_days.sql added (rows whose id starts with "zz"), and any
-- weekly payment list and advance made on GCB since, because those were worked out from it.
-- TEST SCHEMA ONLY. It does not put the work orders' start dates back.

SET search_path TO mis_dev;

DO $$
BEGIN
  IF current_schema() = 'mis' THEN
    RAISE EXCEPTION 'This must not be run on the live schema.';
  END IF;
  IF to_regclass('lb_advances') IS NOT NULL THEN
    DELETE FROM lb_advances WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB');
    DELETE FROM lb_payment_rows WHERE list_id IN (SELECT id FROM lb_payment_lists WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB'));
    DELETE FROM lb_payment_lists WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB');
    UPDATE lb_attendance_days SET locked_by_list_id = NULL WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB');
  END IF;
  DELETE FROM lb_attendance_lines WHERE id LIKE 'zz%';
  DELETE FROM lb_attendance_entries WHERE id LIKE 'zz%';
  DELETE FROM lb_attendance_days WHERE id LIKE 'zz%';
  DELETE FROM lb_wo_engineers WHERE id LIKE 'zz%';
END $$;
