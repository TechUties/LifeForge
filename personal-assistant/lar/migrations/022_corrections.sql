-- S13.1 real-time corrections. Old and new strings live on this row.
-- Events stay content-free. This migration does not create lar.ns_visible.
-- 021 is not part of this slice.
CREATE TABLE lar.corrections (
  id text PRIMARY KEY,
  ns text NOT NULL,
  turn_id text NOT NULL,
  conversation_id text NOT NULL,
  target_kind text NOT NULL CHECK (target_kind IN ('fact', 'preference', 'person', 'instruction')),
  target_field text NOT NULL CHECK (target_field IN ('date', 'name', 'action', 'value')),
  target_record_id text,
  old_value text,
  new_value text NOT NULL,
  span_start integer NOT NULL,
  span_end integer NOT NULL,
  confirmed boolean NOT NULL DEFAULT false,
  status text NOT NULL CHECK (status IN ('applied', 'confirmed', 'reverted')),
  memory_record_id text,
  memory_lineage_id text,
  superseded_record_id text,
  prior_statement text,
  prompt text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (ns, turn_id)
);

CREATE INDEX corrections_ns_conversation ON lar.corrections (ns, conversation_id, created_at DESC);

ALTER TABLE lar.corrections ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.corrections
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.corrections OWNER TO lar_migrate;
REVOKE ALL ON lar.corrections FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON lar.corrections TO lar_app, lar_worker;
GRANT SELECT ON lar.corrections TO lar_backup;
