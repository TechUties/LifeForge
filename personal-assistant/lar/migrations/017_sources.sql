-- S11.3 source onboarding. One row per attempt. Credentials are not columns:
-- they stay in memory until an edge confirm, then move to lar.secrets.
-- A lower clearance cannot read a higher class. This does not replace lar.ns_visible or lar.class_rank.
CREATE TABLE lar.source_onboarding (
  id text PRIMARY KEY,
  ns text NOT NULL,
  state text NOT NULL CHECK (state IN (
    'REQUESTED', 'IDENTIFIED', 'CREDENTIALS_PENDING', 'SANDBOX_TESTING', 'SCOPE_REVIEW',
    'PROPOSED', 'CONFIRMED', 'STORED', 'UNSUPPORTED', 'ABANDONED', 'TEST_FAILED', 'REJECTED'
  )),
  template text,
  source_id text,
  tier text CHECK (tier IS NULL OR tier IN ('read', 'propose')),
  default_class text CHECK (default_class IS NULL OR default_class IN ('public', 'personal', 'sensitive', 'secret')),
  egress_host text,
  schedule_poll text,
  items_seen integer CHECK (items_seen IS NULL OR (items_seen >= 0 AND items_seen <= 20)),
  sensitivity jsonb NOT NULL DEFAULT '{}'::jsonb,
  types jsonb NOT NULL DEFAULT '[]'::jsonb,
  extra_tools jsonb NOT NULL DEFAULT '[]'::jsonb,
  credential_ref text,
  manifest_ref text,
  activation text CHECK (activation IS NULL OR activation IN ('template', 'draft_pr')),
  sync_started boolean NOT NULL DEFAULT false,
  enabled boolean NOT NULL DEFAULT false,
  samples_discarded boolean NOT NULL DEFAULT false,
  created_via text NOT NULL DEFAULT 'conversation' CHECK (created_via IN ('conversation', 'import')),
  confirmed_by text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (ns, source_id),
  CONSTRAINT sync_requires_enabled CHECK (sync_started = false OR enabled = true),
  CONSTRAINT enabled_requires_template CHECK (enabled = false OR activation = 'template'),
  CONSTRAINT credential_only_when_stored CHECK (credential_ref IS NULL OR state = 'STORED')
);

CREATE INDEX source_onboarding_ns_state ON lar.source_onboarding (ns, state);

ALTER TABLE lar.source_onboarding ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.source_onboarding USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));
CREATE POLICY clearance_ceiling ON lar.source_onboarding
  AS RESTRICTIVE
  FOR SELECT
  USING (
    default_class IS NULL
    OR lar.class_rank(default_class) <= lar.class_rank(current_setting('lar.clearance', true))
  );

ALTER TABLE lar.source_onboarding OWNER TO lar_migrate;
REVOKE ALL ON lar.source_onboarding FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON lar.source_onboarding TO lar_app, lar_worker;
GRANT SELECT ON lar.source_onboarding TO lar_backup;
