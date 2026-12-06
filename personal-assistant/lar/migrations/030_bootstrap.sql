-- S11.8 cold-start bootstrap. Interview answers stay on the memory row.
-- These tables keep version, status, and record ids. Events carry ids,
-- version numbers, and status enums. Does not create lar.ns_visible or any
-- function. Does not add ns to a system table. Does not touch 006_sched.sql.
CREATE TABLE lar.bootstrap_runs (
  id text PRIMARY KEY,
  ns text NOT NULL,
  version integer NOT NULL CHECK (version >= 1),
  memory_id text NOT NULL,
  status text NOT NULL CHECK (status IN ('proposed', 'confirmed', 'retracted')),
  outward_use boolean NOT NULL DEFAULT false,
  card_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  confirmed_at timestamptz,
  UNIQUE (ns, version)
);

CREATE INDEX bootstrap_runs_ns ON lar.bootstrap_runs (ns, version DESC);

CREATE TABLE lar.bootstrap_derived (
  id text PRIMARY KEY,
  ns text NOT NULL,
  run_id text NOT NULL,
  version integer NOT NULL CHECK (version >= 1),
  record_kind text NOT NULL CHECK (record_kind IN (
    'memory', 'edge', 'source', 'rhythm_prior'
  )),
  record_id text NOT NULL,
  lineage_id text,
  status text NOT NULL CHECK (status IN ('proposed', 'retracted')),
  outward_use boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX bootstrap_derived_ns ON lar.bootstrap_derived (ns, version, status);

ALTER TABLE lar.bootstrap_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.bootstrap_runs
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.bootstrap_derived ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.bootstrap_derived
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.bootstrap_runs OWNER TO lar_migrate;
ALTER TABLE lar.bootstrap_derived OWNER TO lar_migrate;

REVOKE ALL ON lar.bootstrap_runs FROM PUBLIC;
REVOKE ALL ON lar.bootstrap_derived FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.bootstrap_runs TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.bootstrap_derived TO lar_app, lar_worker;
GRANT SELECT ON lar.bootstrap_runs TO lar_backup;
GRANT SELECT ON lar.bootstrap_derived TO lar_backup;
