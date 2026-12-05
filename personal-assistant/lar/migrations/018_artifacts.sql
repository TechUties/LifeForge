-- S11.6 physical documents. Does not create or replace lar.ns_visible or lar.class_rank.
-- Title, physical location, and extracted text are ciphertext under key_id.
-- The lar-docs bucket is not created here.
CREATE TABLE lar.artifacts (
  id text PRIMARY KEY,
  ns text NOT NULL,
  kind text NOT NULL CHECK (kind IN (
    'lease', 'prescription', 'warranty', 'insurance_policy',
    'id_document', 'contract', 'certificate', 'other'
  )),
  title text NOT NULL,
  physical_location text,
  scan_ref text,
  class text NOT NULL DEFAULT 'sensitive' CHECK (class IN ('public', 'personal', 'sensitive', 'secret')),
  dates jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'active', 'retired')),
  confirmed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  key_id text NOT NULL,
  extracted text
);

CREATE INDEX artifacts_ns_created ON lar.artifacts (ns, created_at DESC);

ALTER TABLE lar.artifacts ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.artifacts USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));
CREATE POLICY clearance_ceiling ON lar.artifacts
  AS RESTRICTIVE
  FOR SELECT
  USING (lar.class_rank(class) <= lar.class_rank(current_setting('lar.clearance', true)));

CREATE TABLE lar.artifact_events (
  id text PRIMARY KEY,
  artifact_id text NOT NULL REFERENCES lar.artifacts (id),
  kind text NOT NULL CHECK (kind IN (
    'renews', 'expires', 'lapses', 'notice_deadline', 'refill_due', 'review'
  )),
  ns text NOT NULL,
  due_at timestamptz,
  lead_time_days int,
  calendar_ref text,
  state text NOT NULL DEFAULT 'proposed' CHECK (state IN ('proposed', 'active', 'retired'))
);

CREATE INDEX artifact_events_ns ON lar.artifact_events (ns, artifact_id);

ALTER TABLE lar.artifact_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.artifact_events USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.artifacts OWNER TO lar_migrate;
ALTER TABLE lar.artifact_events OWNER TO lar_migrate;
REVOKE ALL ON lar.artifacts FROM PUBLIC;
REVOKE ALL ON lar.artifact_events FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.artifacts TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.artifact_events TO lar_app, lar_worker;
GRANT SELECT ON lar.artifacts TO lar_backup;
GRANT SELECT ON lar.artifact_events TO lar_backup;
