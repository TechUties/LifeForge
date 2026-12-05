-- S3.1 attention queue. state() is a stub: manual override, otherwise idle.
CREATE TABLE lar.attention_queue (
  id text PRIMARY KEY,
  ns text NOT NULL,
  kind text NOT NULL,
  item jsonb,
  override_state text,
  deliver_after timestamptz,
  released_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz,
  set_by text
);
ALTER TABLE lar.attention_queue ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.attention_queue
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.attention_queue OWNER TO lar_migrate;
REVOKE ALL ON lar.attention_queue FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.attention_queue TO lar_app, lar_worker;
GRANT SELECT ON lar.attention_queue TO lar_backup;
