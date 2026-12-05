CREATE TABLE lar.delivery_links (
  link_id text PRIMARY KEY,
  ns text NOT NULL,
  bucket text NOT NULL,
  object_key text NOT NULL,
  sha256 text NOT NULL,
  bytes bigint NOT NULL,
  content_type text NOT NULL,
  audience text NOT NULL,
  recipient_ref text,
  token_hash text NOT NULL,
  created_by_run text,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  max_views integer NOT NULL DEFAULT 0,
  views integer NOT NULL DEFAULT 0,
  one_time_view boolean NOT NULL DEFAULT false,
  require_identity text NOT NULL,
  revoked_at timestamptz,
  jurisdiction text NOT NULL DEFAULT 'CH',
  CONSTRAINT delivery_links_audience CHECK (audience IN ('owner', 'tailnet_user', 'external')),
  CONSTRAINT delivery_links_identity CHECK (require_identity IN ('tailnet', 'none'))
);

CREATE INDEX delivery_links_ns ON lar.delivery_links (ns, expires_at);

ALTER TABLE lar.delivery_links ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.delivery_links
  USING (lar.ns_visible(ns));

ALTER TABLE lar.delivery_links OWNER TO lar_migrate;
REVOKE ALL ON lar.delivery_links FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON lar.delivery_links TO lar_app, lar_worker;
GRANT SELECT ON lar.delivery_links TO lar_backup;
