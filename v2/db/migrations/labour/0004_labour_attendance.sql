-- Labour module migration 0004: daily labour entry and the DLR.
--
-- Adds:
--   lb_attendance_days       one row per project per date: open, approved or a no-work day
--   lb_attendance_entries    what one Site Engineer recorded for one work order (or, before the
--                            work order is approved, for one vendor and work head) on one day
--   lb_attendance_lines      the headcount of one labour category in one entry
--   lb_attendance_revisions  changes made to a day after it was approved (R1, R2), old and new kept
--   lb_engineer_absences     a Site Engineer marked absent for a day
--
-- Additive only. Safe to run twice. Undo with 0004_labour_attendance.rollback.sql.
-- Needs 0001, 0002 and 0003 to have been run first.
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
  IF to_regclass('lb_work_orders') IS NULL THEN
    RAISE EXCEPTION 'Run 0001, 0002 and 0003 first.';
  END IF;
END $$;
-- pg-only:end

CREATE TABLE IF NOT EXISTS lb_attendance_days (
  id             TEXT PRIMARY KEY,
  company_id     TEXT NOT NULL REFERENCES companies(id),
  site_id        TEXT NOT NULL REFERENCES sites(id),
  day            TEXT NOT NULL,
  status         TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'approved', 'no_work')),
  revision_no    INTEGER NOT NULL DEFAULT 0 CHECK (revision_no BETWEEN 0 AND 2),
  no_work_reason TEXT CHECK (no_work_reason IS NULL OR no_work_reason IN ('rain', 'holiday', 'client_hold', 'other')),
  no_work_note   TEXT,
  no_work_by     TEXT REFERENCES members(id),
  approved_at    TEXT,
  locked_by_list_id TEXT,
  created_at     TEXT NOT NULL,
  updated_at     TEXT NOT NULL,
  UNIQUE (site_id, day)
);

CREATE TABLE IF NOT EXISTS lb_attendance_entries (
  id             TEXT PRIMARY KEY,
  company_id     TEXT NOT NULL REFERENCES companies(id),
  day_id         TEXT NOT NULL REFERENCES lb_attendance_days(id),
  wo_id          TEXT REFERENCES lb_work_orders(id),
  vendor_id      TEXT NOT NULL REFERENCES lb_vendors(id),
  work_head_id   TEXT NOT NULL REFERENCES lb_work_heads(id),
  engineer_id    TEXT NOT NULL REFERENCES members(id),
  entered_by     TEXT NOT NULL REFERENCES members(id),
  on_behalf_of   TEXT REFERENCES members(id),
  activity_note  TEXT,
  nmr_purpose    TEXT,
  photo_document_id TEXT,
  no_labour      INTEGER NOT NULL DEFAULT 0,
  provisional    INTEGER NOT NULL DEFAULT 0,
  confirmer_id   TEXT REFERENCES members(id),
  confirmed_by   TEXT REFERENCES members(id),
  confirmed_at   TEXT,
  locked_by_bill_id TEXT,
  created_at     TEXT NOT NULL,
  updated_at     TEXT NOT NULL,
  CHECK ((provisional = 1 AND wo_id IS NULL) OR (provisional = 0 AND wo_id IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_lb_att_entries_wo ON lb_attendance_entries (day_id, wo_id, engineer_id) WHERE wo_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_lb_att_entries_prov ON lb_attendance_entries (day_id, vendor_id, work_head_id, engineer_id) WHERE wo_id IS NULL;
CREATE INDEX IF NOT EXISTS ix_lb_att_entries_wo ON lb_attendance_entries (wo_id);
CREATE INDEX IF NOT EXISTS ix_lb_att_entries_confirmer ON lb_attendance_entries (confirmer_id, confirmed_at);

CREATE TABLE IF NOT EXISTS lb_attendance_lines (
  id                  TEXT PRIMARY KEY,
  entry_id            TEXT NOT NULL REFERENCES lb_attendance_entries(id),
  labour_category_id  TEXT NOT NULL REFERENCES lb_labour_categories(id),
  prw_full            INTEGER NOT NULL DEFAULT 0 CHECK (prw_full >= 0),
  prw_half            INTEGER NOT NULL DEFAULT 0 CHECK (prw_half >= 0),
  nmr_full            INTEGER NOT NULL DEFAULT 0 CHECK (nmr_full >= 0),
  nmr_half            INTEGER NOT NULL DEFAULT 0 CHECK (nmr_half >= 0),
  nmr_ot_hours        NUMERIC(6,2) NOT NULL DEFAULT 0 CHECK (nmr_ot_hours >= 0),
  UNIQUE (entry_id, labour_category_id)
);

CREATE TABLE IF NOT EXISTS lb_attendance_revisions (
  id           TEXT PRIMARY KEY,
  day_id       TEXT NOT NULL REFERENCES lb_attendance_days(id),
  revision_no  INTEGER NOT NULL CHECK (revision_no IN (1, 2)),
  reason       TEXT NOT NULL,
  status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'returned')),
  entered_by   TEXT NOT NULL REFERENCES members(id),
  entered_at   TEXT NOT NULL,
  decider_id   TEXT REFERENCES members(id),
  decided_by   TEXT REFERENCES members(id),
  decided_at   TEXT,
  decision_remarks TEXT,
  entry_id     TEXT,
  before       TEXT NOT NULL DEFAULT '{}',
  after        TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_lb_att_revisions_day ON lb_attendance_revisions (day_id);

CREATE TABLE IF NOT EXISTS lb_engineer_absences (
  id         TEXT PRIMARY KEY,
  site_id    TEXT NOT NULL REFERENCES sites(id),
  day        TEXT NOT NULL,
  member_id  TEXT NOT NULL REFERENCES members(id),
  marked_by  TEXT NOT NULL REFERENCES members(id),
  marked_at  TEXT NOT NULL,
  UNIQUE (site_id, day, member_id)
);

-- pg-only:begin
ALTER TABLE lb_attendance_days ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_attendance_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_attendance_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_attendance_revisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_engineer_absences ENABLE ROW LEVEL SECURITY;
-- pg-only:end

INSERT INTO lb_schema_migrations (version, name, applied_at)
SELECT 4, '0004_labour_attendance', CURRENT_TIMESTAMP
WHERE NOT EXISTS (SELECT 1 FROM lb_schema_migrations WHERE version = 4);
