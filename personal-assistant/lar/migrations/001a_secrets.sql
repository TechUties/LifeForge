-- Secret store and per-record shred keys. The KEK never lands in this table.
CREATE TABLE lar.secrets (
  id text PRIMARY KEY,
  ns text NOT NULL,
  name text NOT NULL,
  purpose text NOT NULL,
  ciphertext bytea NOT NULL,
  nonce bytea NOT NULL,
  dek_wrapped bytea NOT NULL,
  kek_id text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  rotated_at timestamptz,
  revoked_at timestamptz,
  UNIQUE (ns, name)
);

ALTER TABLE lar.secrets ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.secrets USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));

CREATE TABLE lar.shred_keys (
  id text PRIMARY KEY,
  ns text NOT NULL,
  wrapped bytea NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  shredded_at timestamptz
);

ALTER TABLE lar.shred_keys ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.shred_keys USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.secrets OWNER TO lar_migrate;
ALTER TABLE lar.shred_keys OWNER TO lar_migrate;

REVOKE ALL ON lar.secrets FROM PUBLIC;
REVOKE ALL ON lar.shred_keys FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON lar.secrets TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.shred_keys TO lar_app, lar_worker;
GRANT SELECT ON lar.secrets TO lar_backup;
GRANT SELECT ON lar.shred_keys TO lar_backup;
