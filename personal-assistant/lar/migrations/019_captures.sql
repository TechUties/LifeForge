-- S11.4 fleeting captures. Does not create or replace lar.ns_visible or lar.class_rank.
-- Object bytes and the transcript live under the row's per-record key.
-- A lower clearance cannot read a higher class.
CREATE TABLE lar.captures (
  id text PRIMARY KEY,
  ns text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('text', 'voice', 'photo')),
  object_ref text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  place_id text,
  class text NOT NULL DEFAULT 'personal' CHECK (class IN ('public', 'personal', 'sensitive', 'secret')),
  transcript text,
  status text NOT NULL CHECK (status IN ('raw', 'promoted', 'deleted')),
  promoted_to text CHECK (promoted_to IS NULL OR promoted_to IN ('memory', 'task', 'draft')),
  key_id text NOT NULL
);

CREATE INDEX captures_ns_created ON lar.captures (ns, created_at DESC);

ALTER TABLE lar.captures ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.captures
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));
CREATE POLICY clearance_ceiling ON lar.captures
  AS RESTRICTIVE
  FOR SELECT
  USING (lar.class_rank(class) <= lar.class_rank(current_setting('lar.clearance', true)));

ALTER TABLE lar.captures OWNER TO lar_migrate;
REVOKE ALL ON lar.captures FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.captures TO lar_app, lar_worker;
GRANT SELECT ON lar.captures TO lar_backup;
