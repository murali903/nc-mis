-- Removes the test data that labour_dummy_15_days.sql added (rows whose id starts with "zz"), and any
-- weekly payment list and advance made on GCB since, because those were worked out from it.
-- TEST SCHEMA ONLY. It does not put the work orders' start dates back.

SET search_path TO mis_dev;

DO $$
BEGIN
  IF current_schema() = 'mis' THEN
    RAISE EXCEPTION 'This must not be run on the live schema.';
  END IF;
  IF to_regclass('lb_tally_payments') IS NOT NULL THEN
    DELETE FROM lb_tally_allocations WHERE payment_id IN (SELECT id FROM lb_tally_payments WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB') OR project_code = 'GCB');
    DELETE FROM lb_tally_payments WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB') OR project_code = 'GCB';
    DELETE FROM lb_tally_imports i WHERE NOT EXISTS (SELECT 1 FROM lb_tally_payments p WHERE p.import_id = i.id);
  END IF;
  IF to_regclass('lb_bills') IS NOT NULL THEN
    DELETE FROM lb_bill_recoveries WHERE bill_id IN (SELECT id FROM lb_bills WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB'));
    DELETE FROM lb_bill_sheets WHERE bill_id IN (SELECT id FROM lb_bills WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB'));
    DELETE FROM lb_bill_debits WHERE bill_id IN (SELECT id FROM lb_bills WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB'));
    DELETE FROM lb_bill_lines WHERE bill_id IN (SELECT id FROM lb_bills WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB'));
    UPDATE lb_attendance_entries SET locked_by_bill_id = NULL WHERE locked_by_bill_id IN (SELECT id FROM lb_bills WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB'));
    DELETE FROM lb_bills WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB');
    DELETE FROM lb_sd_releases WHERE site_id = (SELECT id FROM sites WHERE code = 'GCB');
    UPDATE lb_work_orders SET status = 'active' WHERE status = 'closed' AND site_id = (SELECT id FROM sites WHERE code = 'GCB');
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
