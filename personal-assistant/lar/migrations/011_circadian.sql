-- S5.4 circadian columns on the existing identities table, plus route decisions.
-- Does not create a second identities table. Does not create lar.model_posteriors.
ALTER TABLE lar.identities
  ADD COLUMN tz text,
  ADD COLUMN working_hours jsonb;

CREATE TABLE lar.route_decisions (
  decision_id text PRIMARY KEY,
  ns text NOT NULL,
  request_id text,
  run_id text,
  task_type text NOT NULL,
  initiator text NOT NULL CHECK (initiator IN ('owner', 'scheduler')),
  chosen text NOT NULL,
  defer boolean NOT NULL DEFAULT false,
  explore boolean NOT NULL DEFAULT false,
  policy_version text NOT NULL,
  quiet boolean NOT NULL DEFAULT false,
  privacy text,
  q_min double precision,
  urgency double precision,
  pacing_factor double precision,
  remaining_eur double precision,
  refused text,
  redacted boolean NOT NULL DEFAULT false,
  candidates jsonb NOT NULL DEFAULT '[]'::jsonb,
  record jsonb NOT NULL,
  decided_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX route_decisions_ns ON lar.route_decisions (ns, decided_at DESC);

ALTER TABLE lar.route_decisions ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.route_decisions
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

ALTER TABLE lar.route_decisions OWNER TO lar_migrate;
REVOKE ALL ON lar.route_decisions FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.route_decisions TO lar_app, lar_worker;
GRANT SELECT ON lar.route_decisions TO lar_backup;
