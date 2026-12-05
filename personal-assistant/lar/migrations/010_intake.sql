-- S4.2 intake truth filter. Claim text stays in these tables.
-- Refuted joins the memory supersession reasons. Rows are still versioned;
-- this only widens the existing check so reason refuted can be stored.
DO $$
DECLARE
  cons text;
BEGIN
  SELECT c.conname INTO cons
  FROM pg_constraint c
  JOIN pg_class t ON c.conrelid = t.oid
  JOIN pg_namespace n ON t.relnamespace = n.oid
  WHERE n.nspname = 'lar'
    AND t.relname = 'memory_records'
    AND c.contype = 'c'
    AND pg_get_constraintdef(c.oid) ILIKE '%supersession_reason%';
  IF cons IS NOT NULL THEN
    EXECUTE format('ALTER TABLE lar.memory_records DROP CONSTRAINT %I', cons);
  END IF;
END$$;

ALTER TABLE lar.memory_records ADD CONSTRAINT memory_records_supersession_reason_check
  CHECK (
    supersession_reason IS NULL
    OR supersession_reason IN ('corrected', 'changed_in_world', 'merged', 'expired', 'refuted')
  );

CREATE TABLE lar.intake (
  intake_id text PRIMARY KEY,
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  channel text NOT NULL CHECK (channel IN ('mail', 'chat', 'webhook', 'upload', 'fetch')),
  received_at timestamptz NOT NULL,
  sender_domain text,
  band text CHECK (band IS NULL OR band IN ('trusted', 'check', 'quarantine')),
  record jsonb NOT NULL,
  quarantine boolean NOT NULL DEFAULT false,
  content_trust text NOT NULL DEFAULT 'untrusted',
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX intake_sender_domain_idx ON lar.intake (sender_domain);
CREATE INDEX intake_band_idx ON lar.intake (band);
CREATE INDEX intake_received_at_idx ON lar.intake (received_at);

ALTER TABLE lar.intake ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.intake
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

CREATE TABLE lar.claims (
  claim_id text PRIMARY KEY,
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  intake_id text NOT NULL REFERENCES lar.intake (intake_id),
  kind text NOT NULL CHECK (kind IN (
    'deadline', 'payment_detail', 'schedule', 'price', 'contact', 'policy', 'instruction'
  )),
  text text NOT NULL,
  observed_at timestamptz NOT NULL,
  fresh_until timestamptz,
  verdict text CHECK (verdict IS NULL OR verdict IN ('confirmed', 'refuted', 'unresolved')),
  cross_ref jsonb
);

CREATE INDEX claims_intake_idx ON lar.claims (intake_id);

ALTER TABLE lar.claims ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.claims
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.intake OWNER TO lar_migrate;
ALTER TABLE lar.claims OWNER TO lar_migrate;
REVOKE ALL ON lar.intake FROM PUBLIC;
REVOKE ALL ON lar.claims FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.intake TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.claims TO lar_app, lar_worker;
GRANT SELECT ON lar.intake TO lar_backup;
GRANT SELECT ON lar.claims TO lar_backup;
