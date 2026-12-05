-- NS.1 namespaces. Runs after 001_bus. Does not create or replace lar.ns_visible.
-- lar.namespaces is a system table (no personal content, no RLS).
-- lar.ns_sessions is personal state: ns NOT NULL and lar.ns_visible.
CREATE TABLE lar.namespaces (
  ns          text PRIMARY KEY,
  kind        text NOT NULL CHECK (kind IN ('person', 'joint')),
  principals  text[] NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  settings    jsonb NOT NULL DEFAULT '{}'::jsonb,
  CHECK (cardinality(principals) >= 1),
  CHECK (array_position(principals, NULL) IS NULL),
  CHECK (kind <> 'joint' OR ns LIKE 'joint:%'),
  CHECK (kind <> 'person' OR ns NOT LIKE 'joint:%')
);

CREATE TABLE lar.ns_sessions (
  id          text PRIMARY KEY,
  ns          text NOT NULL REFERENCES lar.namespaces (ns),
  device_id   text,
  principal   text,
  started_at  timestamptz,
  ended_at    timestamptz,
  auth_method text
);

CREATE INDEX ns_sessions_device_started ON lar.ns_sessions (device_id, started_at DESC);

ALTER TABLE lar.ns_sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.ns_sessions
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.namespaces OWNER TO lar_migrate;
ALTER TABLE lar.ns_sessions OWNER TO lar_migrate;

REVOKE ALL ON lar.namespaces FROM PUBLIC;
REVOKE ALL ON lar.ns_sessions FROM PUBLIC;

-- lar_backup is created BYPASSRLS in 001_bus. Repeat the create only when that role is missing.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_backup') THEN
    CREATE ROLE lar_backup NOLOGIN BYPASSRLS;
  END IF;
END$$;

GRANT SELECT, INSERT, UPDATE ON lar.namespaces TO lar_app;
GRANT SELECT ON lar.namespaces TO lar_worker, lar_backup;
GRANT SELECT, INSERT, UPDATE ON lar.ns_sessions TO lar_app, lar_worker;
GRANT SELECT ON lar.ns_sessions TO lar_backup;

REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.namespaces FROM lar_backup;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.ns_sessions FROM lar_backup;
REVOKE ALL ON lar.namespaces FROM lar_relay;
REVOKE ALL ON lar.ns_sessions FROM lar_relay;
