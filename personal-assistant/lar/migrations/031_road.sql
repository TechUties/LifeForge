-- S13.8 the road not taken. Journal text stays on these rows, encrypted
-- with a per-entry key that already lives in lar.shred_keys (001a).
-- Erasure deletes that key and the row. This is the documented exception
-- to supersession: the tombstone is the content-free event, not a new
-- history row. Does not create lar.ns_visible, does not recreate
-- lar.shred_keys or lar.model_posteriors, and does not edit 006_sched.
CREATE TABLE lar.road_not_taken (
  entry_id text PRIMARY KEY CHECK (entry_id ~ '^rn_[0-9A-HJKMNP-TV-Z]{26}$'),
  ns text NOT NULL,
  decision_id text NOT NULL CHECK (decision_id ~ '^d_[0-9A-HJKMNP-TV-Z]{26}$'),
  key_id text NOT NULL,
  content_ct bytea NOT NULL,
  content_nonce bytea NOT NULL,
  watch_source text NOT NULL CHECK (watch_source IN ('memory', 'calendar', 'watchlist')),
  fact_key text NOT NULL DEFAULT '',
  watch_ref text NOT NULL DEFAULT '',
  check_every text NOT NULL,
  reopen_on date,
  flagged_by text NOT NULL CHECK (flagged_by IN ('owner', 'lar')),
  class text NOT NULL CHECK (class IN ('public', 'personal', 'sensitive', 'secret')),
  confirmed_at timestamptz NOT NULL,
  witness_id text CHECK (witness_id IS NULL OR witness_id ~ '^wr_[0-9A-HJKMNP-TV-Z]{26}$'),
  dissent_id text CHECK (dissent_id IS NULL OR dissent_id ~ '^ds_[0-9A-HJKMNP-TV-Z]{26}$'),
  simulation_id text CHECK (simulation_id IS NULL OR simulation_id ~ '^(sim_)?[0-9A-HJKMNP-TV-Z]{26}$'),
  trigger_id text NOT NULL CHECK (trigger_id ~ '^[0-9A-HJKMNP-TV-Z]{26}$'),
  card_id text,
  card_state text CHECK (card_state IS NULL OR card_state IN ('open', 'dismissed', 'snoozed', 'reopened')),
  snooze_until timestamptz,
  fired_at timestamptz,
  successor_decision_id text CHECK (
    successor_decision_id IS NULL OR successor_decision_id ~ '^d_[0-9A-HJKMNP-TV-Z]{26}$'
  ),
  reminded boolean NOT NULL DEFAULT false,
  pending jsonb NOT NULL DEFAULT '[]'::jsonb,
  object_key text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX road_not_taken_ns ON lar.road_not_taken (ns, decision_id);

CREATE TABLE lar.road_proposals (
  proposal_id text PRIMARY KEY CHECK (proposal_id ~ '^[0-9A-HJKMNP-TV-Z]{26}$'),
  ns text NOT NULL,
  decision_id text NOT NULL CHECK (decision_id ~ '^d_[0-9A-HJKMNP-TV-Z]{26}$'),
  key_id text NOT NULL,
  content_ct bytea NOT NULL,
  content_nonce bytea NOT NULL,
  watch_source text NOT NULL CHECK (watch_source IN ('memory', 'calendar', 'watchlist')),
  fact_key text NOT NULL DEFAULT '',
  watch_ref text NOT NULL DEFAULT '',
  check_every text NOT NULL,
  reopen_on date,
  class text NOT NULL CHECK (class IN ('public', 'personal', 'sensitive', 'secret')),
  witness_id text CHECK (witness_id IS NULL OR witness_id ~ '^wr_[0-9A-HJKMNP-TV-Z]{26}$'),
  dissent_id text CHECK (dissent_id IS NULL OR dissent_id ~ '^ds_[0-9A-HJKMNP-TV-Z]{26}$'),
  simulation_id text CHECK (simulation_id IS NULL OR simulation_id ~ '^(sim_)?[0-9A-HJKMNP-TV-Z]{26}$'),
  card_id text NOT NULL,
  status text NOT NULL CHECK (status IN ('proposed', 'declined', 'recorded')),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX road_proposals_ns ON lar.road_proposals (ns, status, created_at DESC);

ALTER TABLE lar.road_not_taken ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.road_not_taken
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.road_proposals ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.road_proposals
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.road_not_taken OWNER TO lar_migrate;
ALTER TABLE lar.road_proposals OWNER TO lar_migrate;

REVOKE ALL ON lar.road_not_taken FROM PUBLIC;
REVOKE ALL ON lar.road_proposals FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON lar.road_not_taken TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.road_proposals TO lar_app, lar_worker;
GRANT SELECT ON lar.road_not_taken TO lar_backup;
GRANT SELECT ON lar.road_proposals TO lar_backup;

-- Erase removes the per-entry key. The existing shred update stays available.
GRANT DELETE ON lar.shred_keys TO lar_app, lar_worker;
