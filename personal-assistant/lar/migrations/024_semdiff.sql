-- S13.4 semantic diffs. Claim text stays on these rows.
-- Events stay content-free. This migration does not create lar.ns_visible.
-- Does not touch 008a, 011, 015, or 021.
CREATE TABLE lar.semantic_drafts (
  id text PRIMARY KEY,
  ns text NOT NULL,
  draft_id text NOT NULL,
  rev integer NOT NULL CHECK (rev >= 1),
  body text NOT NULL,
  status text NOT NULL CHECK (status IN ('open', 'final')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (ns, draft_id, rev)
);

CREATE INDEX semantic_drafts_ns ON lar.semantic_drafts (ns, draft_id, rev);

CREATE TABLE lar.semantic_claims (
  id text PRIMARY KEY,
  ns text NOT NULL,
  draft_id text NOT NULL,
  rev integer NOT NULL,
  claim_type text NOT NULL CHECK (claim_type IN ('fact', 'commitment', 'request', 'opinion', 'number')),
  strength text NOT NULL CHECK (strength IN ('hedged', 'plain', 'emphatic')),
  claim_text text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX semantic_claims_ns ON lar.semantic_claims (ns, draft_id, rev);

CREATE TABLE lar.semantic_diffs (
  id text PRIMARY KEY,
  ns text NOT NULL,
  draft_id text NOT NULL,
  from_rev integer NOT NULL,
  to_rev integer NOT NULL,
  payload jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX semantic_diffs_ns ON lar.semantic_diffs (ns, draft_id, to_rev);

CREATE TABLE lar.semantic_changes (
  id text PRIMARY KEY,
  ns text NOT NULL,
  diff_id text NOT NULL,
  change_id text NOT NULL,
  op text NOT NULL CHECK (op IN ('added', 'softened', 'removed', 'strengthened', 'replaced')),
  status text NOT NULL CHECK (status IN ('proposed', 'accepted', 'rejected')),
  claim_ref text,
  claim_type text,
  before_text text,
  after_text text,
  claim_text text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (ns, diff_id, change_id)
);

CREATE INDEX semantic_changes_ns ON lar.semantic_changes (ns, diff_id);

CREATE TABLE lar.semantic_edit_signals (
  id text PRIMARY KEY,
  ns text NOT NULL,
  diff_id text NOT NULL,
  change_id text NOT NULL,
  status text NOT NULL CHECK (status IN ('proposed')),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX semantic_edit_signals_ns ON lar.semantic_edit_signals (ns, diff_id);

ALTER TABLE lar.semantic_drafts ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.semantic_drafts
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.semantic_claims ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.semantic_claims
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.semantic_diffs ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.semantic_diffs
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.semantic_changes ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.semantic_changes
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.semantic_edit_signals ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.semantic_edit_signals
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.semantic_drafts OWNER TO lar_migrate;
ALTER TABLE lar.semantic_claims OWNER TO lar_migrate;
ALTER TABLE lar.semantic_diffs OWNER TO lar_migrate;
ALTER TABLE lar.semantic_changes OWNER TO lar_migrate;
ALTER TABLE lar.semantic_edit_signals OWNER TO lar_migrate;

REVOKE ALL ON lar.semantic_drafts FROM PUBLIC;
REVOKE ALL ON lar.semantic_claims FROM PUBLIC;
REVOKE ALL ON lar.semantic_diffs FROM PUBLIC;
REVOKE ALL ON lar.semantic_changes FROM PUBLIC;
REVOKE ALL ON lar.semantic_edit_signals FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.semantic_drafts TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.semantic_claims TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.semantic_diffs TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.semantic_changes TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.semantic_edit_signals TO lar_app, lar_worker;
GRANT SELECT ON lar.semantic_drafts TO lar_backup;
GRANT SELECT ON lar.semantic_claims TO lar_backup;
GRANT SELECT ON lar.semantic_diffs TO lar_backup;
GRANT SELECT ON lar.semantic_changes TO lar_backup;
GRANT SELECT ON lar.semantic_edit_signals TO lar_backup;
