-- Labour module migration 0005: shift hours on manpower items, and a standard list of trades.
--
-- Adds:
--   lb_wo_items.hours_per_day   for a manpower (daily wage) item: how many hours one man-day is, 8 or 12.
--                               Empty on piece rate and overtime items, and on items made before this.
--   twelve standard trades in lb_work_head_names, for every company, unless it already has one of that name
--
-- Additive only. Safe to run twice. Undo with 0005_labour_hours_and_trades.rollback.sql.
-- Needs 0001 to 0004 to have been run first.
--
-- BEFORE RUNNING: choose the schema in the same run, for example
--     SET search_path TO mis_dev;      (test)
--     SET search_path TO mis;          (live)

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('sites') IS NULL OR to_regclass('members') IS NULL THEN
    RAISE EXCEPTION 'Wrong schema: no "sites" and "members" tables here. Run SET search_path TO <schema>; first.';
  END IF;
  IF to_regclass('lb_attendance_days') IS NULL THEN
    RAISE EXCEPTION 'Run 0001 to 0004 first.';
  END IF;
END $$;
-- pg-only:end

ALTER TABLE lb_wo_items ADD COLUMN IF NOT EXISTS hours_per_day INTEGER;

-- The standard trades. "created_by" must name a person, so each company's are entered under its earliest user;
-- a company with no users yet gets none (they can be typed in later).
INSERT INTO lb_work_head_names (id, company_id, name, active, created_by, created_at)
SELECT 'wn-' || c.id || '-' || s.code, c.id, s.name, 1,
       (SELECT m.id FROM members m WHERE m.company_id = c.id ORDER BY m.id LIMIT 1), CURRENT_TIMESTAMP
FROM companies c
CROSS JOIN (
            SELECT '01' AS code, 'Shuttering' AS name
  UNION ALL SELECT '02', 'Bar bending'
  UNION ALL SELECT '03', 'Concrete'
  UNION ALL SELECT '04', 'Masonry'
  UNION ALL SELECT '05', 'Plastering'
  UNION ALL SELECT '06', 'Flooring'
  UNION ALL SELECT '07', 'Painting'
  UNION ALL SELECT '08', 'Plumbing'
  UNION ALL SELECT '09', 'Electrical'
  UNION ALL SELECT '10', 'Waterproofing'
  UNION ALL SELECT '11', 'Earthwork'
  UNION ALL SELECT '12', 'Housekeeping'
) s
WHERE EXISTS (SELECT 1 FROM members m WHERE m.company_id = c.id)
  AND NOT EXISTS (SELECT 1 FROM lb_work_head_names x
                  WHERE x.id = 'wn-' || c.id || '-' || s.code
                     OR (x.company_id = c.id AND lower(x.name) = lower(s.name)));

INSERT INTO lb_schema_migrations (version, name, applied_at)
SELECT 5, '0005_labour_hours_and_trades', CURRENT_TIMESTAMP
WHERE NOT EXISTS (SELECT 1 FROM lb_schema_migrations WHERE version = 5);
