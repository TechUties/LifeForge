-- S11.5 portable export rows. Credentials are not a column: connector
-- restores stay disabled, need re-auth, and never start a sync.
CREATE TABLE lar.export_rows (
  ns text NOT NULL,
  kind text NOT NULL CHECK (kind IN (
    'memory', 'persona', 'graph', 'connector', 'erasure', 'values', 'card', 'road', 'witness'
  )),
  row_id text NOT NULL,
  body jsonb NOT NULL,
  PRIMARY KEY (ns, kind, row_id),
  CHECK (
    kind <> 'connector'
    OR (
      body->>'status' = 'disabled'
      AND body->>'needs_reauth' = 'true'
      AND coalesce(body->>'sync_started', 'false') = 'false'
      AND (body->'auth'->'credential_ref') = 'null'::jsonb
      AND NOT jsonb_exists(body, 'password')
      AND NOT jsonb_exists(body, 'secret')
      AND NOT jsonb_exists(body, 'token')
      AND NOT jsonb_exists(body, 'credentials')
      AND NOT jsonb_exists(body, 'raw_mail')
      AND NOT jsonb_exists(body, 'activity_payload')
      AND NOT jsonb_exists(coalesce(body->'auth', '{}'::jsonb), 'password')
      AND NOT jsonb_exists(coalesce(body->'auth', '{}'::jsonb), 'secret')
      AND NOT jsonb_exists(coalesce(body->'auth', '{}'::jsonb), 'token')
      AND NOT jsonb_exists(coalesce(body->'auth', '{}'::jsonb), 'credentials')
    )
  ),
  CHECK (
    kind <> 'erasure'
    OR body = jsonb_build_object('id', body->>'id')
  )
);

ALTER TABLE lar.export_rows ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.export_rows
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.export_rows OWNER TO lar_migrate;
REVOKE ALL ON lar.export_rows FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.export_rows TO lar_app, lar_worker;
GRANT SELECT ON lar.export_rows TO lar_backup;
