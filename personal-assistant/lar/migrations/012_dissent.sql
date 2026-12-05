-- S6.2 dissent, weight memory, and urgency overrides.
-- Concern text stays on the row and the card. Events stay content-free.
-- This migration does not create lar.ns_visible and does not create 007 or 009.
CREATE TABLE lar.dissents (
  dissent_id text PRIMARY KEY,
  ns text NOT NULL,
  run_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  domain text NOT NULL CHECK (domain IN ('finance', 'comms', 'schedule', 'infra', 'health', 'legal', 'other')),
  decision_kind text NOT NULL CHECK (decision_kind IN ('proposal', 'task', 'draft', 'plan')),
  decision_id text NOT NULL,
  concern text NOT NULL CHECK (char_length(concern) <= 200),
  weakness_kind text NOT NULL CHECK (weakness_kind IN (
    'assumption', 'data_gap', 'timing', 'recipient_risk', 'cost', 'security', 'reversibility'
  )),
  cite_uri text NOT NULL,
  cite_quote text,
  paths jsonb NOT NULL,
  p_harm double precision NOT NULL,
  severity double precision NOT NULL,
  r double precision NOT NULL,
  weight_at_time double precision NOT NULL,
  confidence jsonb,
  state text NOT NULL CHECK (state IN ('shown', 'suppressed_urgency', 'resolved')),
  owner_choice text CHECK (owner_choice IS NULL OR owner_choice IN ('proceed', 'revise')),
  outcome_status text NOT NULL DEFAULT 'pending' CHECK (outcome_status IN ('pending', 'no_harm', 'harm', 'benefit', 'unknown')),
  outcome_observed_at timestamptz,
  outcome_evidence text,
  outcome_assessed_by text CHECK (outcome_assessed_by IS NULL OR outcome_assessed_by IN ('owner', 'rule', 'lar')),
  post_send_review boolean NOT NULL DEFAULT false,
  repeat_count integer NOT NULL DEFAULT 0,
  card_id text,
  job_id text,
  outcome_due_at timestamptz,
  UNIQUE (ns, decision_kind, decision_id)
);

CREATE INDEX dissents_ns_pattern ON lar.dissents (ns, domain, weakness_kind, created_at DESC);
CREATE INDEX dissents_ns_job ON lar.dissents (ns, job_id);

ALTER TABLE lar.dissents ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.dissents
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

CREATE TABLE lar.dissent_weights (
  ns text NOT NULL,
  domain text NOT NULL CHECK (domain IN ('finance', 'comms', 'schedule', 'infra', 'health', 'legal', 'other')),
  weakness_kind text NOT NULL CHECK (weakness_kind IN (
    'assumption', 'data_gap', 'timing', 'recipient_risk', 'cost', 'security', 'reversibility'
  )),
  w double precision NOT NULL DEFAULT 1.0,
  floor double precision NOT NULL DEFAULT 0.2,
  tolerance_lineage_id text,
  PRIMARY KEY (ns, domain, weakness_kind),
  CHECK (floor >= 0.2 AND floor <= 3.0),
  CHECK (w >= floor AND w <= 3.0)
);

ALTER TABLE lar.dissent_weights ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.dissent_weights
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

CREATE TABLE lar.urgency_overrides (
  override_id text PRIMARY KEY,
  ns text NOT NULL,
  job_id text NOT NULL,
  deadline timestamptz NOT NULL,
  entered_at timestamptz NOT NULL DEFAULT now(),
  reason_code text NOT NULL,
  time_left_min double precision,
  lead_min double precision,
  est_minutes_remaining double precision,
  suppressed_dissents jsonb NOT NULL DEFAULT '[]'::jsonb,
  shipped_version integer,
  shipped_score double precision,
  open_critique_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  review_card_id text,
  review_due_at timestamptz,
  reviewed_at timestamptz,
  ship_at timestamptz,
  draft_ref text,
  checkpoint_id text,
  deepwork_state text,
  shipped boolean NOT NULL DEFAULT false
);

CREATE INDEX urgency_ns_job ON lar.urgency_overrides (ns, job_id, entered_at DESC);

ALTER TABLE lar.urgency_overrides ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.urgency_overrides
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

ALTER TABLE lar.dissents OWNER TO lar_migrate;
ALTER TABLE lar.dissent_weights OWNER TO lar_migrate;
ALTER TABLE lar.urgency_overrides OWNER TO lar_migrate;

REVOKE ALL ON lar.dissents FROM PUBLIC;
REVOKE ALL ON lar.dissent_weights FROM PUBLIC;
REVOKE ALL ON lar.urgency_overrides FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.dissents TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.dissent_weights TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.urgency_overrides TO lar_app, lar_worker;
GRANT SELECT ON lar.dissents TO lar_backup;
GRANT SELECT ON lar.dissent_weights TO lar_backup;
GRANT SELECT ON lar.urgency_overrides TO lar_backup;
