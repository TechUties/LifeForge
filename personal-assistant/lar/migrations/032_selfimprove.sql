-- S5.5 self-improvement cases. The stripped draft lives here so the owner
-- can review it. Events stay content-free. This file does not add ns to a
-- system table and does not touch lar.activity.
CREATE TABLE lar.selfimprove_cases (
  case_id text PRIMARY KEY CHECK (case_id ~ '^[0-9A-HJKMNP-TV-Z]{26}$'),
  ns text NOT NULL,
  failure_class text NOT NULL CHECK (failure_class IN (
    'POLICY_DENIED', 'NEEDS_CONFIRMATION', 'TOOL_UNAVAILABLE', 'TIMEOUT', 'RATE_LIMITED',
    'BUDGET_EXHAUSTED', 'PROVIDER_ERROR', 'VERIFICATION_FAILED', 'PRIVACY_BLOCKED',
    'INPUT_INVALID', 'PROMPT_INJECTION_SUSPECTED', 'PRIVILEGE_FORBIDDEN', 'NETWORK_UNPROTECTED',
    'MIGRATION_BLOCKED', 'STORAGE_PRESSURE', 'AUTHORSHIP_BOUNDARY', 'CONTEXT_INSUFFICIENT', 'UNKNOWN'
  )),
  tool text NOT NULL CHECK (tool ~ '^[a-z0-9_.:-]{1,64}$'),
  task_type text NOT NULL CHECK (task_type ~ '^[a-z0-9_.:-]{1,64}$'),
  occurrence_count integer NOT NULL CHECK (occurrence_count >= 3),
  status text NOT NULL CHECK (status IN ('opened', 'proposed', 'rejected', 'merged_by_owner')),
  cluster_hash text NOT NULL CHECK (cluster_hash ~ '^sha256:[0-9a-f]{64}$'),
  strip_status text CHECK (strip_status IS NULL OR strip_status IN ('pass', 'fail')),
  suite_status text CHECK (suite_status IS NULL OR suite_status IN ('pass', 'fail')),
  reject_reason text CHECK (reject_reason IS NULL OR reject_reason IN (
    'strip_failed', 'suite_failed', 'protected_path', 'owner'
  )),
  patch_hash text CHECK (patch_hash IS NULL OR patch_hash ~ '^sha256:[0-9a-f]{64}$'),
  eval_delta double precision,
  replaced integer NOT NULL DEFAULT 0,
  branch text CHECK (branch IS NULL OR branch ~ '^lar/selfimprove-[0-9A-HJKMNP-TV-Z]{26}$'),
  n_activity integer NOT NULL DEFAULT 0,
  n_eval integer NOT NULL DEFAULT 0,
  n_revert integer NOT NULL DEFAULT 0,
  n_diagnosis integer NOT NULL DEFAULT 0,
  draft jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT selfimprove_reject_reason CHECK (
    (status = 'rejected' AND reject_reason IS NOT NULL)
    OR (status <> 'rejected' AND reject_reason IS NULL)
  )
);

CREATE UNIQUE INDEX selfimprove_cluster ON lar.selfimprove_cases (ns, cluster_hash);
CREATE INDEX selfimprove_ns_status ON lar.selfimprove_cases (ns, status, created_at DESC);

ALTER TABLE lar.selfimprove_cases ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.selfimprove_cases
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.selfimprove_cases OWNER TO lar_migrate;

REVOKE ALL ON lar.selfimprove_cases FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON lar.selfimprove_cases TO lar_app, lar_worker;
GRANT SELECT ON lar.selfimprove_cases TO lar_backup;
