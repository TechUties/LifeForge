-- S11.7 external trigger monitoring. Obligation text, source URLs, extracted
-- deadlines, and impact sentences stay on these rows. Events carry ids,
-- counts, hashes, and timestamps. Does not touch 006_sched.sql. Does not
-- create lar.ns_visible or any function.
CREATE TABLE lar.watchlist (
  id text PRIMARY KEY,
  ns text NOT NULL,
  category text NOT NULL CHECK (category IN (
    'tax', 'regulatory', 'insurance', 'visa_permit', 'school_calendar', 'other'
  )),
  obligation text NOT NULL,
  sources jsonb NOT NULL,
  schedule text NOT NULL,
  impact_hint text NOT NULL,
  status text NOT NULL CHECK (status IN ('proposed', 'active', 'paused')),
  proposed_by text NOT NULL CHECK (proposed_by IN ('lar', 'owner')),
  confirmed_at timestamptz,
  class text NOT NULL DEFAULT 'personal' CHECK (class = 'personal'),
  allow_hosts jsonb NOT NULL DEFAULT '[]'::jsonb,
  last_checked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX watchlist_ns ON lar.watchlist (ns, status, last_checked_at);

CREATE TABLE lar.watch_checks (
  id text PRIMARY KEY,
  ns text NOT NULL,
  entry_id text NOT NULL,
  source_url text NOT NULL,
  source_kind text NOT NULL CHECK (source_kind IN ('official', 'secondary')),
  fetched_at timestamptz NOT NULL,
  content_hash text NOT NULL,
  extracted jsonb NOT NULL DEFAULT '{}'::jsonb,
  changed boolean NOT NULL,
  content_trust text NOT NULL DEFAULT 'untrusted' CHECK (content_trust = 'untrusted'),
  class text NOT NULL DEFAULT 'public' CHECK (class = 'public'),
  tool text NOT NULL CHECK (tool IN ('mcp_fetch', 'mcp_playwright')),
  tier text NOT NULL DEFAULT 'read' CHECK (tier = 'read'),
  egress text NOT NULL DEFAULT 'lar_egress' CHECK (egress = 'lar_egress'),
  decision text NOT NULL CHECK (decision IN ('allow', 'deny', 'hold', 'warn')),
  dialed boolean NOT NULL,
  host text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX watch_checks_ns ON lar.watch_checks (ns, entry_id, fetched_at DESC);

CREATE TABLE lar.watch_claims (
  id text PRIMARY KEY,
  ns text NOT NULL,
  entry_id text NOT NULL,
  status text NOT NULL CHECK (status IN ('needs_you', 'triggered')),
  sources_agreeing integer NOT NULL,
  sources_checked integer NOT NULL,
  old_hash text NOT NULL,
  new_hash text NOT NULL,
  old_at timestamptz,
  new_at timestamptz NOT NULL,
  impact text NOT NULL,
  card_id text NOT NULL,
  proposal_id text,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX watch_claims_ns ON lar.watch_claims (ns, entry_id, created_at DESC);

ALTER TABLE lar.watchlist ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.watchlist
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.watch_checks ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.watch_checks
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.watch_claims ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.watch_claims
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.watchlist OWNER TO lar_migrate;
ALTER TABLE lar.watch_checks OWNER TO lar_migrate;
ALTER TABLE lar.watch_claims OWNER TO lar_migrate;

REVOKE ALL ON lar.watchlist FROM PUBLIC;
REVOKE ALL ON lar.watch_checks FROM PUBLIC;
REVOKE ALL ON lar.watch_claims FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.watchlist TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.watch_checks TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.watch_claims TO lar_app, lar_worker;
GRANT SELECT ON lar.watchlist TO lar_backup;
GRANT SELECT ON lar.watch_checks TO lar_backup;
GRANT SELECT ON lar.watch_claims TO lar_backup;
