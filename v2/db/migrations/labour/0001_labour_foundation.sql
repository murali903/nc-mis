-- Labour module migration 0001: foundation.
--
-- Adds:
--   lb_schema_migrations   which labour migrations have been applied
--   sites                  four new nullable columns (client, start_date,
--                          tally_cost_centre, project_status)
--   lb_project_members     labour role per user per project
--   lb_global_roles        head-office labour roles
--   lb_member_limits       work order approval limit per person
--
-- Additive only. Safe to run twice. Undo with 0001_labour_foundation.rollback.sql.
--
-- BEFORE RUNNING: choose the schema in the same session, for example
--     SET search_path TO mis_dev;      (test)
--     SET search_path TO mis;          (live)
-- The first block refuses to continue if the schema has no "sites" table, so the
-- tables can never be created in the wrong place.

-- pg-only:begin
DO $$
BEGIN
  IF to_regclass('sites') IS NULL OR to_regclass('members') IS NULL THEN
    RAISE EXCEPTION 'Wrong schema: no "sites" and "members" tables here. Run SET search_path TO <schema>; first.';
  END IF;
END $$;
-- pg-only:end

CREATE TABLE IF NOT EXISTS lb_schema_migrations (
  version     INTEGER PRIMARY KEY,
  name        TEXT NOT NULL,
  applied_at  TEXT NOT NULL
);

-- The project is the shared "sites" row. These columns are unused by every
-- existing screen; NULL project_status means "follow sites.active".
ALTER TABLE sites ADD COLUMN IF NOT EXISTS client TEXT;
ALTER TABLE sites ADD COLUMN IF NOT EXISTS start_date TEXT;
ALTER TABLE sites ADD COLUMN IF NOT EXISTS tally_cost_centre TEXT;
ALTER TABLE sites ADD COLUMN IF NOT EXISTS project_status TEXT CHECK (project_status IN ('active', 'on_hold', 'closed'));

CREATE TABLE IF NOT EXISTS lb_project_members (
  id          TEXT PRIMARY KEY,
  company_id  TEXT NOT NULL REFERENCES companies(id),
  site_id     TEXT NOT NULL REFERENCES sites(id),
  member_id   TEXT NOT NULL REFERENCES members(id),
  role        TEXT NOT NULL CHECK (role IN ('pm', 'qs', 'site_engineer')),
  active      INTEGER NOT NULL DEFAULT 1,
  created_by  TEXT NOT NULL REFERENCES members(id),
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL,
  UNIQUE (site_id, member_id)
);
CREATE INDEX IF NOT EXISTS ix_lb_project_members_member ON lb_project_members(member_id);

CREATE TABLE IF NOT EXISTS lb_global_roles (
  id          TEXT PRIMARY KEY,
  company_id  TEXT NOT NULL REFERENCES companies(id),
  member_id   TEXT NOT NULL REFERENCES members(id),
  role        TEXT NOT NULL CHECK (role IN ('managing_partner', 'accounts', 'viewer', 'backup_approver')),
  created_by  TEXT NOT NULL REFERENCES members(id),
  created_at  TEXT NOT NULL,
  UNIQUE (member_id, role)
);

-- No row = no authority to approve or issue a work order on one's own.
CREATE TABLE IF NOT EXISTS lb_member_limits (
  member_id     TEXT PRIMARY KEY REFERENCES members(id),
  company_id    TEXT NOT NULL REFERENCES companies(id),
  wo_limit      NUMERIC(14,2) CHECK (wo_limit IS NULL OR wo_limit >= 0),
  wo_unlimited  INTEGER NOT NULL DEFAULT 0,
  updated_by    TEXT NOT NULL REFERENCES members(id),
  updated_at    TEXT NOT NULL
);

-- The tables are reached only through the application server. Row level security
-- with no policy keeps Supabase's public API from reading or writing them.
-- pg-only:begin
ALTER TABLE lb_schema_migrations ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_project_members ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_global_roles ENABLE ROW LEVEL SECURITY;
ALTER TABLE lb_member_limits ENABLE ROW LEVEL SECURITY;
-- pg-only:end

INSERT INTO lb_schema_migrations (version, name, applied_at)
SELECT 1, '0001_labour_foundation', CURRENT_TIMESTAMP
WHERE NOT EXISTS (SELECT 1 FROM lb_schema_migrations WHERE version = 1);
