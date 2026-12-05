-- S10.1 push subscriptions. Endpoint and keys stay in this table.
-- Events carry the subscription id only.
CREATE TABLE lar.push_subscriptions (
  id text PRIMARY KEY,
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  principal_id text NOT NULL,
  endpoint text NOT NULL,
  p256dh text NOT NULL,
  auth text NOT NULL,
  device_label text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  last_ok_at timestamptz,
  revoked_at timestamptz
);

CREATE UNIQUE INDEX push_subscriptions_active_endpoint
  ON lar.push_subscriptions (ns, endpoint)
  WHERE revoked_at IS NULL;

ALTER TABLE lar.push_subscriptions ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.push_subscriptions
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.push_subscriptions OWNER TO lar_migrate;
REVOKE ALL ON lar.push_subscriptions FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.push_subscriptions TO lar_app, lar_worker;
GRANT SELECT ON lar.push_subscriptions TO lar_backup;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.push_subscriptions FROM lar_backup;
