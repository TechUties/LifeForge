-- S4.1 versioned memory. A change inserts version n+1. The previous row is only
-- marked superseded or retracted; its statement is not rewritten except when
-- the owner retracts it, and then only to a tombstone.
CREATE TABLE lar.memory_records (
  id text PRIMARY KEY,
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  lineage_id text NOT NULL,
  version integer NOT NULL CHECK (version >= 1),
  kind text NOT NULL CHECK (kind IN (
    'routine', 'person', 'standing_decision', 'preference', 'fact',
    'project', 'commitment', 'voice', 'bootstrap'
  )),
  subject_refs text[] NOT NULL DEFAULT '{}',
  statement text NOT NULL,
  structured jsonb NOT NULL DEFAULT '{}'::jsonb,
  scope text NOT NULL DEFAULT 'owner',
  privacy_class text NOT NULL CHECK (privacy_class IN ('local_only', 'tailnet', 'cloud_ok')),
  sensitivity text NOT NULL DEFAULT 'personal' CHECK (sensitivity IN ('public', 'personal', 'sensitive', 'secret')),
  source jsonb NOT NULL,
  authority text NOT NULL CHECK (authority IN ('owner_stated', 'owner_confirmed', 'inferred')),
  confidence real NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
  evidence_count integer NOT NULL DEFAULT 1 CHECK (evidence_count >= 0),
  status text NOT NULL CHECK (status IN ('proposed', 'active', 'superseded', 'retracted', 'expired')),
  valid_from timestamptz NOT NULL DEFAULT now(),
  valid_to timestamptz,
  supersedes text REFERENCES lar.memory_records (id) DEFERRABLE INITIALLY DEFERRED,
  superseded_by text REFERENCES lar.memory_records (id) DEFERRABLE INITIALLY DEFERRED,
  supersession_reason text CHECK (
    supersession_reason IS NULL
    OR supersession_reason IN ('corrected', 'changed_in_world', 'merged', 'expired')
  ),
  decay_half_life_days integer,
  last_used_at timestamptz,
  embedding_id text,
  key_id text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (lineage_id, version)
);

CREATE UNIQUE INDEX one_active_per_lineage
  ON lar.memory_records (lineage_id)
  WHERE status = 'active';

CREATE FUNCTION lar.memory_forbid_content_update() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF NEW.id IS DISTINCT FROM OLD.id
     OR NEW.ns IS DISTINCT FROM OLD.ns
     OR NEW.lineage_id IS DISTINCT FROM OLD.lineage_id
     OR NEW.version IS DISTINCT FROM OLD.version
     OR NEW.kind IS DISTINCT FROM OLD.kind
     OR NEW.authority IS DISTINCT FROM OLD.authority
     OR NEW.key_id IS DISTINCT FROM OLD.key_id
     OR NEW.created_at IS DISTINCT FROM OLD.created_at
  THEN
    RAISE EXCEPTION 'memory_records_append_only';
  END IF;

  -- Retraction may replace the statement with a tombstone. Nothing else may.
  IF NEW.status = 'retracted' AND OLD.status IS DISTINCT FROM 'retracted' THEN
    RETURN NEW;
  END IF;

  IF NEW.statement IS DISTINCT FROM OLD.statement
     OR NEW.structured IS DISTINCT FROM OLD.structured
     OR NEW.source IS DISTINCT FROM OLD.source
     OR NEW.confidence IS DISTINCT FROM OLD.confidence
     OR NEW.evidence_count IS DISTINCT FROM OLD.evidence_count
     OR NEW.privacy_class IS DISTINCT FROM OLD.privacy_class
     OR NEW.sensitivity IS DISTINCT FROM OLD.sensitivity
     OR NEW.scope IS DISTINCT FROM OLD.scope
     OR NEW.subject_refs IS DISTINCT FROM OLD.subject_refs
     OR NEW.supersedes IS DISTINCT FROM OLD.supersedes
     OR NEW.embedding_id IS DISTINCT FROM OLD.embedding_id
     OR NEW.decay_half_life_days IS DISTINCT FROM OLD.decay_half_life_days
     OR NEW.valid_from IS DISTINCT FROM OLD.valid_from
  THEN
    RAISE EXCEPTION 'memory_records_append_only';
  END IF;

  IF NEW.status IS DISTINCT FROM OLD.status
     AND NEW.status NOT IN ('superseded', 'expired', 'retracted')
  THEN
    RAISE EXCEPTION 'memory_records_append_only';
  END IF;
  RETURN NEW;
END;
$$;

CREATE TRIGGER memory_records_append_only
  BEFORE UPDATE ON lar.memory_records
  FOR EACH ROW
  EXECUTE FUNCTION lar.memory_forbid_content_update();

ALTER TABLE lar.memory_records ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.memory_records
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

-- Append-only erasure list. System table: ids only, no personal content.
CREATE TABLE lar.shred_tombstones (
  key_id text NOT NULL,
  record_ref text NOT NULL,
  erased_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (key_id, record_ref)
);

ALTER TABLE lar.memory_records OWNER TO lar_migrate;
ALTER TABLE lar.shred_tombstones OWNER TO lar_migrate;
ALTER FUNCTION lar.memory_forbid_content_update() OWNER TO lar_migrate;

REVOKE ALL ON lar.memory_records FROM PUBLIC;
REVOKE ALL ON lar.shred_tombstones FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.memory_forbid_content_update() FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON lar.memory_records TO lar_app, lar_worker;
GRANT SELECT ON lar.memory_records TO lar_backup;
GRANT SELECT, INSERT ON lar.shred_tombstones TO lar_app, lar_worker;
GRANT SELECT ON lar.shred_tombstones TO lar_backup;
GRANT EXECUTE ON FUNCTION lar.memory_forbid_content_update() TO lar_app, lar_worker;
