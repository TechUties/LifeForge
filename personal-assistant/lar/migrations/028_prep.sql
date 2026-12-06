-- S13.7 high-stakes prep. Claims, questions, positions, and debrief answers
-- stay on these rows. Events carry ids, enums, and counts.
-- The folder_ref is a path reference. This migration does not create a bucket.
-- Does not touch 006, 015, 021, or 022. Does not create lar.ns_visible.
CREATE TABLE lar.prep_types (
  id text PRIMARY KEY,
  ns text NOT NULL,
  event_type text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (ns, event_type)
);

CREATE INDEX prep_types_ns ON lar.prep_types (ns, event_type);

CREATE TABLE lar.prep_proposals (
  id text PRIMARY KEY,
  ns text NOT NULL,
  event_type text NOT NULL,
  event_ref text NOT NULL,
  title text NOT NULL,
  description text NOT NULL DEFAULT '',
  when_at timestamptz,
  with_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
  simulation_ref text,
  status text NOT NULL CHECK (status IN ('proposed', 'declined', 'drafted')),
  card jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (simulation_ref IS NULL OR simulation_ref ~ '^[0-9A-HJKMNP-TV-Z]{26}$')
);

CREATE INDEX prep_proposals_ns ON lar.prep_proposals (ns, created_at DESC);

CREATE TABLE lar.prep_dossiers (
  id text PRIMARY KEY,
  ns text NOT NULL,
  proposal_id text,
  event_type text NOT NULL,
  event_ref text NOT NULL,
  when_at timestamptz,
  with_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
  known jsonb NOT NULL DEFAULT '[]'::jsonb,
  unknown jsonb NOT NULL DEFAULT '[]'::jsonb,
  likely_questions jsonb NOT NULL DEFAULT '[]'::jsonb,
  positions jsonb NOT NULL DEFAULT '[]'::jsonb,
  risks jsonb NOT NULL DEFAULT '[]'::jsonb,
  simulation_ref text,
  debrief_prompt jsonb NOT NULL,
  class text NOT NULL CHECK (class IN ('public', 'personal', 'sensitive', 'secret')),
  status text NOT NULL CHECK (status IN ('draft', 'confirmed')),
  route text NOT NULL,
  folder_ref text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (simulation_ref IS NULL OR simulation_ref ~ '^[0-9A-HJKMNP-TV-Z]{26}$'),
  CHECK (folder_ref LIKE 'kb-private/lar/prep/%')
);

CREATE INDEX prep_dossiers_ns ON lar.prep_dossiers (ns, status, created_at DESC);

CREATE TABLE lar.prep_debriefs (
  id text PRIMARY KEY,
  ns text NOT NULL,
  dossier_id text NOT NULL,
  answers jsonb NOT NULL,
  memory_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX prep_debriefs_ns ON lar.prep_debriefs (ns, dossier_id);

ALTER TABLE lar.prep_types ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.prep_types
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.prep_proposals ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.prep_proposals
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.prep_dossiers ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.prep_dossiers
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.prep_debriefs ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.prep_debriefs
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.prep_types OWNER TO lar_migrate;
ALTER TABLE lar.prep_proposals OWNER TO lar_migrate;
ALTER TABLE lar.prep_dossiers OWNER TO lar_migrate;
ALTER TABLE lar.prep_debriefs OWNER TO lar_migrate;

REVOKE ALL ON lar.prep_types FROM PUBLIC;
REVOKE ALL ON lar.prep_proposals FROM PUBLIC;
REVOKE ALL ON lar.prep_dossiers FROM PUBLIC;
REVOKE ALL ON lar.prep_debriefs FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.prep_types TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.prep_proposals TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.prep_dossiers TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.prep_debriefs TO lar_app, lar_worker;
GRANT SELECT ON lar.prep_types TO lar_backup;
GRANT SELECT ON lar.prep_proposals TO lar_backup;
GRANT SELECT ON lar.prep_dossiers TO lar_backup;
GRANT SELECT ON lar.prep_debriefs TO lar_backup;
