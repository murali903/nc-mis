-- TEST DATA ONLY. Fills the last 15 days of daily labour on project GCB so the DLR register and the
-- weekly payment list have something to show. NEVER run this on the live schema: it refuses to.
--
-- What it does, on the schema chosen in the first line:
--   * moves the start date of GCB's active work orders back, so the earlier days count
--   * assigns the project's first Site Engineer to any active work order that has nobody
--   * for each of the last 15 days that has no labour record yet: an approved day with one entry per
--     active work order (carpenters and helpers, numbers varying by day); Sundays become "No work: Holiday"
-- Every row it adds has an id starting with "zz", so remove_labour_dummy.sql can take them out again.
-- Safe to run twice: days that already exist are left alone.

SET search_path TO mis_dev;

DO $$
DECLARE
  v_today  date := (now() AT TIME ZONE 'Asia/Kolkata')::date;
  v_stamp  text;
  v_site   text;
  v_co     text;
  v_eng    text;
  v_boss   text;
  v_carp   text;
  v_help   text;
  v_day    text;
  v_entry  text;
  d        date;
  w        record;
  k        int;
BEGIN
  IF current_schema() = 'mis' THEN
    RAISE EXCEPTION 'This is test data. It must not be run on the live schema.';
  END IF;
  IF to_regclass('lb_attendance_days') IS NULL THEN
    RAISE EXCEPTION 'The labour tables are not in this schema.';
  END IF;
  SELECT id, company_id INTO v_site, v_co FROM sites WHERE code = 'GCB';
  IF v_site IS NULL THEN RAISE EXCEPTION 'Project GCB not found.'; END IF;
  SELECT pm.member_id INTO v_eng FROM lb_project_members pm
   WHERE pm.site_id = v_site AND pm.role = 'site_engineer' AND pm.active = 1 ORDER BY pm.created_at LIMIT 1;
  IF v_eng IS NULL THEN RAISE EXCEPTION 'GCB has no Site Engineer on its labour team.'; END IF;
  SELECT reports_to INTO v_boss FROM members WHERE id = v_eng;
  IF v_boss IS NULL THEN RAISE EXCEPTION 'The Site Engineer reports to nobody, so nobody could have confirmed the days.'; END IF;
  SELECT id INTO v_carp FROM lb_labour_categories WHERE company_id = v_co AND name = 'Carpenter';
  SELECT id INTO v_help FROM lb_labour_categories WHERE company_id = v_co AND name = 'Male helper';
  IF v_carp IS NULL OR v_help IS NULL THEN RAISE EXCEPTION 'Labour categories Carpenter and Male helper are needed.'; END IF;

  UPDATE lb_work_orders SET start_date = (v_today - 16)::text
   WHERE site_id = v_site AND status = 'active' AND (start_date IS NULL OR start_date > (v_today - 16)::text);

  INSERT INTO lb_wo_engineers (id, wo_id, member_id, assigned_by, assigned_at)
  SELECT 'zz' || substr(md5('eng' || o.id), 1, 10), o.id, v_eng, v_boss, to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')
    FROM lb_work_orders o
   WHERE o.site_id = v_site AND o.status = 'active'
     AND NOT EXISTS (SELECT 1 FROM lb_wo_engineers g WHERE g.wo_id = o.id AND g.removed_at IS NULL);

  FOR i IN 1..15 LOOP
    d := v_today - i;
    CONTINUE WHEN EXISTS (SELECT 1 FROM lb_attendance_days x WHERE x.site_id = v_site AND x.day = d::text);
    v_day   := 'zz' || substr(md5('day' || v_site || d::text), 1, 10);
    v_stamp := to_char(d + time '13:00', 'YYYY-MM-DD HH24:MI:SS');          -- 6:30 pm in India, stored as UTC
    IF extract(dow FROM d) = 0 THEN
      INSERT INTO lb_attendance_days (id, company_id, site_id, day, status, no_work_reason, no_work_note, no_work_by, created_at, updated_at)
      VALUES (v_day, v_co, v_site, d::text, 'no_work', 'holiday', 'ZZ dummy data: Sunday', v_boss, v_stamp, v_stamp);
      CONTINUE;
    END IF;
    INSERT INTO lb_attendance_days (id, company_id, site_id, day, status, approved_at, created_at, updated_at)
    VALUES (v_day, v_co, v_site, d::text, 'approved', v_stamp, v_stamp, v_stamp);
    FOR w IN SELECT o.id, o.vendor_id, o.work_head_id FROM lb_work_orders o WHERE o.site_id = v_site AND o.status = 'active' LOOP
      v_entry := 'zz' || substr(md5('entry' || w.id || d::text), 1, 10);
      k := abs(hashtext(w.id || d::text));
      INSERT INTO lb_attendance_entries (id, company_id, day_id, wo_id, vendor_id, work_head_id, engineer_id, entered_by, activity_note,
                                         no_labour, provisional, confirmer_id, confirmed_by, confirmed_at, created_at, updated_at)
      VALUES (v_entry, v_co, v_day, w.id, w.vendor_id, w.work_head_id, v_eng, v_eng, 'ZZ dummy data: Block ' || chr(65 + k % 3),
              0, 0, v_boss, v_boss, v_stamp, v_stamp, v_stamp);
      INSERT INTO lb_attendance_lines (id, entry_id, labour_category_id, prw_full, prw_half)
      VALUES ('zz' || substr(md5('l1' || v_entry), 1, 10), v_entry, v_carp, 5 + k % 6, k % 3),
             ('zz' || substr(md5('l2' || v_entry), 1, 10), v_entry, v_help, 2 + (k / 7) % 4, 0);
    END LOOP;
  END LOOP;
END $$;

SELECT d.day, d.status, COUNT(DISTINCT e.id) AS entries, COALESCE(SUM(l.prw_full + l.prw_half * 0.5), 0) AS man_days
  FROM lb_attendance_days d
  LEFT JOIN lb_attendance_entries e ON e.day_id = d.id
  LEFT JOIN lb_attendance_lines l ON l.entry_id = e.id
 WHERE d.site_id = (SELECT id FROM sites WHERE code = 'GCB')
 GROUP BY d.day, d.status ORDER BY d.day;
