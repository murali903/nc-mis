-- Labour module migration 0003: work orders.
--
-- Adds:
--   lb_work_orders     a labour work order: one vendor, one work head, on one project
--   lb_wo_revisions    the terms of a work order, one row per version (R0 until Phase 3)
--   lb_wo_items        the items of one version: piece rate, manpower, manpower overtime
--   lb_wo_engineers    Site Engineers who enter daily labour for a work order
--
-- Additive only. Safe to run twice. Undo with 0003_labour_work_orders.rollback.sql.
-- Needs 0001 and 0002 to have been run first.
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
  IF to_regclass('lb_vendors') IS NULL OR to_regclass('lb_sub_heads') IS NULL THEN
    RAISE EXCEPTION 'Run 0001_labour_foundation.sql and 0002_labour_masters.sql first.';
  END IF;
END $$;
-- pg-only:end

CREATE TABLE IF NOT EXISTS lb_work_orders (
  id            TEXT PRIMARY KEY,
  company_id    TEXT NOT NULL REFERENCES companies(id),
  number        TEXT,
  site_id       TEXT NOT NULL REFERENCES sites(id),
  work_head_id  TEXT NOT NULL REFERENCES lb_work_heads(id),
  vendor_id     TEXT NOT NULL REFERENCES lb_vendors(id),
  wo_date       TEXT,
  start_date    TEXT,
  in_charge_id  TEXT REFERENCES members(id),
  status        TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'pending_approval', 'active', 'closed', 'cancelled')),
  current_revision_id TEXT,
  waiting_on    TEXT REFERENCES members(id),
  involved      TEXT NOT NULL DEFAULT '[]',
  created_by    TEXT NOT NULL REFERENCES members(id),
  submitted_by  TEXT REFERENCES members(id),
  submitted_at  TEXT,
  decided_by    TEXT REFERENCES members(id),
  decided_at    TEXT,
  last_remarks  TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_lb_work_orders_number ON lb_work_orders (company_id, number) WHERE number IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_lb_work_orders_site ON lb_work_orders (site_id, status);
CREATE INDEX IF NOT EXISTS ix_lb_work_orders_wait ON lb_work_orders (waiting_on);

CREATE TABLE IF NOT EXISTS lb_wo_revisions (
  id                TEXT PRIMARY KEY,
  wo_id             TEXT NOT NULL REFERENCES lb_work_orders(id),
  revision_no       INTEGER NOT NULL DEFAULT 0,
  validity_months   INTEGER,
  expiry_date       TEXT,
  expected_strength INTEGER,
  weekly_advance_per_person NUMERIC(14,2),
  sd_pct            NUMERIC(5,2),
  terms             TEXT,
  value             NUMERIC(14,2) NOT NULL DEFAULT 0,
  reason            TEXT,
  apply_to_earlier  INTEGER NOT NULL DEFAULT 0,
  status            TEXT NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'pending_approval', 'approved', 'superseded')),
  approved_by       TEXT REFERENCES members(id),
  approved_at       TEXT,
  created_at        TEXT NOT NULL,
  UNIQUE (wo_id, revision_no)
);

CREATE TABLE IF NOT EXISTS lb_wo_items (
  id            TEXT PRIMARY KEY,
  revision_id   TEXT NOT NULL REFERENCES lb_wo_revisions(id),
  line_no       INTEGER NOT NULL,
  basis         TEXT NOT NULL CHECK (basis IN ('prw', 'nmr', 'nmr_ot')),
  sub_head_id   TEXT REFERENCES lb_sub_heads(id),
  labour_category_id TEXT REFERENCES lb_labour_categories(id),
  unit          TEXT NOT NULL,
  quantity      NUMERIC(14,3) NOT NULL CHECK (quantity >= 0),
  rate          NUMERIC(14,2) NOT NULL CHECK (rate >= 0),
  CHECK ((basis = 'prw' AND sub_head_id IS NOT NULL AND labour_category_id IS NULL)
      OR (basis <> 'prw' AND labour_category_id IS NOT NULL AND sub_head_id IS NULL))
);
CREATE INDEX IF NOT EXISTS ix_lb_wo_items_revision ON lb_wo_items (revision_id);

CREATE TABLE IF NOT EXISTS lb_wo_engineers (
  id           TEXT PRIMARY KEY,
  wo_id        TEXT NOT NULL REFERENCES lb_work_orders(id),
  member_id    TEXT NOT NULL REFERENCES members(id),
  assigned_by  TEXT NOT NULL REFERENCES members(id),
  assigned_at  TEXT NOT NULL,
  removed_at   TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_lb_wo_engineers_open ON lb_wo_engineers (wo_id, member_id) WHERE removed_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_lb_wo_engineers_member ON lb_wo_engineers (member_id);

-- pg-only:begin
ALTER TABLE lb_work_orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_wo_revisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_wo_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_wo_engineers ENABLE ROW LEVEL SECURITY;
-- pg-only:end

INSERT INTO lb_schema_migrations (version, name, applied_at)
SELECT 3, '0003_labour_work_orders', CURRENT_TIMESTAMP
WHERE NOT EXISTS (SELECT 1 FROM lb_schema_migrations WHERE version = 3);
