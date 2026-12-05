-- Migration ledger (MIG.1). Personal data tables arrive in later slices.
CREATE SCHEMA IF NOT EXISTS lar;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_migrate') THEN
    CREATE ROLE lar_migrate NOLOGIN;
  END IF;
END$$;

CREATE TABLE IF NOT EXISTS lar.schema_migrations (
  id text PRIMARY KEY,
  version int NOT NULL,
  domain text NOT NULL,
  checksum text NOT NULL,
  direction text NOT NULL CHECK (direction IN ('up', 'down')),
  status text NOT NULL CHECK (status IN ('applied', 'rolled_back', 'failed')),
  snapshot_test_id text,
  applied_at timestamptz NOT NULL DEFAULT now(),
  applied_by text NOT NULL,
  duration_ms int
);

ALTER TABLE lar.schema_migrations OWNER TO lar_migrate;

GRANT USAGE ON SCHEMA lar TO CURRENT_USER;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.schema_migrations TO CURRENT_USER;