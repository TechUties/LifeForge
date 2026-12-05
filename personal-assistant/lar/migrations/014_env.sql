-- S10.2 environment state. Profile ids and scores only.
-- Signal text (SSID, DHCP) is not stored.
CREATE TABLE lar.env_state (
  ns text NOT NULL PRIMARY KEY REFERENCES lar.namespaces (ns),
  profile text,
  source text NOT NULL CHECK (source IN ('manual', 'detected', 'default')),
  confidence double precision NOT NULL,
  since timestamptz NOT NULL,
  override_until timestamptz,
  streak_profile text,
  streak_count integer NOT NULL DEFAULT 0,
  pending_profile text,
  pending_card_id text,
  updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE lar.env_state ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.env_state
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.env_state OWNER TO lar_migrate;
REVOKE ALL ON lar.env_state FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.env_state TO lar_app, lar_worker;
GRANT SELECT ON lar.env_state TO lar_backup;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.env_state FROM lar_backup;
