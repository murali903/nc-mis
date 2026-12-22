-- Labour module migration 0002: masters.
--
-- Adds:
--   lb_work_head_names     company-wide list of trades (Shuttering, Brickwork ...)
--   lb_work_heads          a trade within a project
--   lb_sub_heads           a measurable item under a work head, with BOQ quantity
--   lb_labour_categories   company-wide list of worker types, with the nine starting ones
--   lb_vendors             labour contractors
--
-- Company settings for the module are rows in the existing "settings" table with keys
-- starting "labour."; none are created here (the application supplies the defaults).
--
-- Additive only. Safe to run twice. Undo with 0002_labour_masters.rollback.sql.
-- Needs 0001_labour_foundation.sql to have been run first.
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
  IF to_regclass('lb_schema_migrations') IS NULL THEN
    RAISE EXCEPTION 'Run 0001_labour_foundation.sql first.';
  END IF;
END $$;
-- pg-only:end

CREATE TABLE IF NOT EXISTS lb_work_head_names (
  id          TEXT PRIMARY KEY,
  company_id  TEXT NOT NULL REFERENCES companies(id),
  name        TEXT NOT NULL,
  active      INTEGER NOT NULL DEFAULT 1,
  created_by  TEXT NOT NULL REFERENCES members(id),
  created_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_lb_work_head_names ON lb_work_head_names (company_id, lower(name));

CREATE TABLE IF NOT EXISTS lb_work_heads (
  id           TEXT PRIMARY KEY,
  company_id   TEXT NOT NULL REFERENCES companies(id),
  site_id      TEXT NOT NULL REFERENCES sites(id),
  name_id      TEXT NOT NULL REFERENCES lb_work_head_names(id),
  description  TEXT,
  status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'closed')),
  created_by   TEXT NOT NULL REFERENCES members(id),
  created_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL,
  UNIQUE (site_id, name_id)
);

CREATE TABLE IF NOT EXISTS lb_sub_heads (
  id             TEXT PRIMARY KEY,
  company_id     TEXT NOT NULL REFERENCES companies(id),
  work_head_id   TEXT NOT NULL REFERENCES lb_work_heads(id),
  name           TEXT NOT NULL,
  unit           TEXT NOT NULL CHECK (unit IN ('sq m', 'cu m', 'kg', 'tonne', 'running m', 'number')),
  boq_quantity   NUMERIC(14,3) NOT NULL DEFAULT 0 CHECK (boq_quantity >= 0),
  specification  TEXT,
  active         INTEGER NOT NULL DEFAULT 1,
  created_by     TEXT NOT NULL REFERENCES members(id),
  created_at     TEXT NOT NULL,
  updated_at     TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_lb_sub_heads ON lb_sub_heads (work_head_id, lower(name));

CREATE TABLE IF NOT EXISTS lb_labour_categories (
  id           TEXT PRIMARY KEY,
  company_id   TEXT NOT NULL REFERENCES companies(id),
  name         TEXT NOT NULL,
  skill_level  TEXT NOT NULL CHECK (skill_level IN ('skilled', 'semi_skilled', 'unskilled')),
  active       INTEGER NOT NULL DEFAULT 1,
  sort_order   INTEGER NOT NULL DEFAULT 100
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_lb_labour_categories ON lb_labour_categories (company_id, lower(name));

CREATE TABLE IF NOT EXISTS lb_vendors (
  id                 TEXT PRIMARY KEY,
  company_id         TEXT NOT NULL REFERENCES companies(id),
  code               TEXT NOT NULL,
  name               TEXT NOT NULL,
  contact_person     TEXT,
  mobile             TEXT NOT NULL,
  address            TEXT,
  trades             TEXT NOT NULL DEFAULT '[]',
  pan                TEXT,
  gst_registered     INTEGER NOT NULL DEFAULT 0,
  gstin              TEXT,
  gst_rate           NUMERIC(5,2),
  tds_rate           NUMERIC(5,2),
  bank_account_name  TEXT,
  bank_account_no    TEXT,
  bank_ifsc          TEXT,
  bank_name          TEXT,
  tally_ledger_name  TEXT,
  status             TEXT NOT NULL DEFAULT 'incomplete' CHECK (status IN ('incomplete', 'active', 'blocked')),
  created_by         TEXT NOT NULL REFERENCES members(id),
  created_at         TEXT NOT NULL,
  updated_at         TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_lb_vendors_code ON lb_vendors (company_id, code);
CREATE UNIQUE INDEX IF NOT EXISTS ux_lb_vendors_pan ON lb_vendors (company_id, pan) WHERE pan IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_lb_vendors_ledger ON lb_vendors (company_id, lower(tally_ledger_name)) WHERE tally_ledger_name IS NOT NULL;

-- The nine starting labour categories, for every company, unless it already has one of that name.
INSERT INTO lb_labour_categories (id, company_id, name, skill_level, sort_order)
SELECT 'lc-' || c.id || '-' || s.code, c.id, s.name, s.skill_level, s.sort_order
FROM companies c
CROSS JOIN (
            SELECT '01' AS code, 'Carpenter' AS name, 'skilled' AS skill_level, 10 AS sort_order
  UNION ALL SELECT '02', 'Bar bender',    'skilled',   20
  UNION ALL SELECT '03', 'Mason',         'skilled',   30
  UNION ALL SELECT '04', 'Tile mason',    'skilled',   40
  UNION ALL SELECT '05', 'Painter',       'skilled',   50
  UNION ALL SELECT '06', 'Plumber',       'skilled',   60
  UNION ALL SELECT '07', 'Electrician',   'skilled',   70
  UNION ALL SELECT '08', 'Male helper',   'unskilled', 80
  UNION ALL SELECT '09', 'Female helper', 'unskilled', 90
) s
WHERE NOT EXISTS (SELECT 1 FROM lb_labour_categories x
                  WHERE x.id = 'lc-' || c.id || '-' || s.code
                     OR (x.company_id = c.id AND lower(x.name) = lower(s.name)));

-- pg-only:begin
ALTER TABLE lb_work_head_names ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_work_heads ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_sub_heads ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_labour_categories ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_vendors ENABLE ROW LEVEL SECURITY;
-- pg-only:end

INSERT INTO lb_schema_migrations (version, name, applied_at)
SELECT 2, '0002_labour_masters', CURRENT_TIMESTAMP
WHERE NOT EXISTS (SELECT 1 FROM lb_schema_migrations WHERE version = 2);
