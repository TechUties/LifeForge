-- S3.1 card projection. Card jsonb holds structure, label codes, and data_refs.
-- Answer text lives in lar.card_bodies and is shredded with its card.
CREATE TABLE lar.cards (
  card_id text PRIMARY KEY,
  ns text NOT NULL,
  run_id text,
  state text NOT NULL,
  card jsonb NOT NULL,
  updated_seq integer NOT NULL,
  updated_at timestamptz NOT NULL
);
ALTER TABLE lar.cards ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.cards
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

CREATE TABLE lar.card_bodies (
  body_id text PRIMARY KEY,
  ns text NOT NULL,
  card_id text NOT NULL,
  ciphertext bytea NOT NULL,
  nonce bytea NOT NULL,
  key_wrapped bytea NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE lar.card_bodies ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.card_bodies
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.cards OWNER TO lar_migrate;
ALTER TABLE lar.card_bodies OWNER TO lar_migrate;
REVOKE ALL ON lar.cards FROM PUBLIC;
REVOKE ALL ON lar.card_bodies FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.cards TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.card_bodies TO lar_app, lar_worker;
GRANT SELECT ON lar.cards TO lar_backup;
GRANT SELECT ON lar.card_bodies TO lar_backup;
