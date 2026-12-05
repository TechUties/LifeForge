CREATE TABLE lar.proposals (
  id text PRIMARY KEY,
  ns text NOT NULL,
  run_id text,
  call_id text,
  tool text NOT NULL,
  arguments jsonb NOT NULL,
  arguments_hash text NOT NULL,
  preview text NOT NULL,
  principal text NOT NULL,
  side_effect text NOT NULL,
  external boolean NOT NULL,
  reversible boolean NOT NULL,
  status text NOT NULL CHECK (status IN ('pending', 'confirmed', 'rejected', 'expired', 'executed', 'failed')),
  edited_arguments jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  resolved_at timestamptz,
  resolved_by text,
  result jsonb
);
ALTER TABLE lar.proposals ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.proposals USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));

CREATE TABLE lar.call_parts (
  id text PRIMARY KEY,
  ns text NOT NULL,
  call_id text NOT NULL,
  part text NOT NULL,
  seq integer NOT NULL,
  mime text NOT NULL,
  ciphertext bytea NOT NULL,
  nonce bytea NOT NULL,
  key_wrapped bytea NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);
ALTER TABLE lar.call_parts ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.call_parts USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.proposals OWNER TO lar_migrate;
ALTER TABLE lar.call_parts OWNER TO lar_migrate;
REVOKE ALL ON lar.proposals FROM PUBLIC;
REVOKE ALL ON lar.call_parts FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON lar.proposals TO lar_app, lar_worker;
GRANT SELECT ON lar.proposals TO lar_backup;
GRANT SELECT, INSERT ON lar.call_parts TO lar_app, lar_worker;
GRANT SELECT ON lar.call_parts TO lar_backup;
