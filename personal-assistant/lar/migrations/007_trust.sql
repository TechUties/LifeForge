-- S6.1 activity log and calibration summaries.
-- secret_id and kind stay nullable so lar-core/secrets.py can insert
-- (ns, secret_id, kind) once this table exists. Other columns default.
-- why stores a label code. The sentence is rendered at read time.
CREATE TABLE lar.activity (
  activity_id text PRIMARY KEY DEFAULT gen_random_uuid()::text,
  ns text NOT NULL,
  time timestamptz NOT NULL DEFAULT now(),
  run_id text,
  actor text CHECK (actor IS NULL OR actor IN ('lar', 'owner', 'scheduler', 'agent_runner')),
  action text,
  target text,
  side_effect_class text CHECK (side_effect_class IS NULL OR side_effect_class IN ('read', 'draft', 'propose', 'commit')),
  outcome text CHECK (outcome IS NULL OR outcome IN ('succeeded', 'failed', 'proposed', 'confirmed', 'rejected', 'cancelled', 'skipped')),
  failure_class text CHECK (failure_class IS NULL OR failure_class IN (
    'POLICY_DENIED', 'NEEDS_CONFIRMATION', 'TOOL_UNAVAILABLE', 'TIMEOUT', 'RATE_LIMITED',
    'BUDGET_EXHAUSTED', 'PROVIDER_ERROR', 'VERIFICATION_FAILED', 'PRIVACY_BLOCKED',
    'INPUT_INVALID', 'PROMPT_INJECTION_SUSPECTED', 'PRIVILEGE_FORBIDDEN', 'NETWORK_UNPROTECTED',
    'MIGRATION_BLOCKED', 'STORAGE_PRESSURE', 'AUTHORSHIP_BOUNDARY', 'CONTEXT_INSUFFICIENT', 'UNKNOWN'
  )),
  retryable boolean,
  why text,
  cost_eur double precision,
  route text,
  confidence jsonb,
  undo jsonb,
  secret_id text,
  kind text,
  call_id text,
  event_id text
);

CREATE INDEX activity_ns_time ON lar.activity (ns, time DESC);

ALTER TABLE lar.activity ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.activity
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

CREATE TABLE lar.calibration (
  ns text NOT NULL,
  task_type text NOT NULL,
  calibration_model text NOT NULL,
  n_outcomes integer NOT NULL,
  brier double precision NOT NULL,
  ece double precision NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ns, task_type)
);

ALTER TABLE lar.calibration ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.calibration
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

ALTER TABLE lar.activity OWNER TO lar_migrate;
ALTER TABLE lar.calibration OWNER TO lar_migrate;

REVOKE ALL ON lar.activity FROM PUBLIC;
REVOKE ALL ON lar.calibration FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.activity TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.calibration TO lar_app, lar_worker;
GRANT SELECT ON lar.activity TO lar_backup;
GRANT SELECT ON lar.calibration TO lar_backup;
