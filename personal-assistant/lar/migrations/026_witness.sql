-- S13.3 accountable witness. Prose stays on these rows.
-- Events carry ids and hashes only. This migration does not create lar.ns_visible.
-- Does not touch 008b, 008c, 011, 015, 021, 022, 023, 024, or 025.
CREATE TABLE lar.witness_opt_ins (
  ns text NOT NULL,
  category text NOT NULL CHECK (category IN ('financial>1000', 'medical', 'legal', 'employment', 'housing')),
  principal text NOT NULL,
  status text NOT NULL CHECK (status = 'on'),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ns, category, principal)
);

CREATE INDEX witness_opt_ins_ns ON lar.witness_opt_ins (ns, category);

CREATE TABLE lar.witness_records (
  witness_id text PRIMARY KEY CHECK (witness_id ~ '^wr_[0-9A-HJKMNP-TV-Z]{26}$'),
  ns text NOT NULL,
  decision_id text NOT NULL,
  category text NOT NULL CHECK (category IN ('financial>1000', 'medical', 'legal', 'employment', 'housing')),
  seq integer NOT NULL CHECK (seq >= 1),
  prev_hash text NOT NULL CHECK (prev_hash ~ '^sha256:[0-9a-f]{64}$'),
  hash text NOT NULL CHECK (hash ~ '^sha256:[0-9a-f]{64}$'),
  record jsonb NOT NULL,
  prose jsonb NOT NULL DEFAULT '{}'::jsonb,
  sig text NOT NULL,
  key_id text NOT NULL,
  unanchored boolean NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (ns, seq)
);

CREATE INDEX witness_records_ns ON lar.witness_records (ns, created_at DESC);

ALTER TABLE lar.witness_opt_ins ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.witness_opt_ins
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.witness_records ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.witness_records
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.witness_opt_ins OWNER TO lar_migrate;
ALTER TABLE lar.witness_records OWNER TO lar_migrate;

REVOKE ALL ON lar.witness_opt_ins FROM PUBLIC;
REVOKE ALL ON lar.witness_records FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.witness_opt_ins TO lar_app, lar_worker;
GRANT SELECT, INSERT ON lar.witness_records TO lar_app, lar_worker;
GRANT SELECT ON lar.witness_opt_ins TO lar_backup;
GRANT SELECT ON lar.witness_records TO lar_backup;
