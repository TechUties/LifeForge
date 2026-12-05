-- S13.5 cross-lingual drafts. Gloss and draft text stay on these rows.
-- Events carry language codes only. This migration does not create lar.ns_visible.
-- Does not touch 008a, 011, 015, or 021.
CREATE TABLE lar.lang_people (
  id text PRIMARY KEY,
  ns text NOT NULL,
  person text NOT NULL,
  preferred_lang text CHECK (preferred_lang IN ('de', 'en')),
  last_owner_lang text CHECK (last_owner_lang IN ('de', 'en')),
  thread_lang text CHECK (thread_lang IN ('de', 'en')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (ns, person)
);

CREATE INDEX lang_people_ns ON lar.lang_people (ns, person);

CREATE TABLE lar.lang_intents (
  id text PRIMARY KEY,
  ns text NOT NULL,
  gloss text NOT NULL,
  fields jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX lang_intents_ns ON lar.lang_intents (ns);

CREATE TABLE lar.lang_overrides (
  id text PRIMARY KEY,
  ns text NOT NULL,
  person text NOT NULL,
  lang text NOT NULL CHECK (lang IN ('de', 'en')),
  status text NOT NULL CHECK (status IN ('proposed', 'active', 'rejected', 'superseded')),
  version integer NOT NULL CHECK (version >= 1),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX lang_overrides_ns ON lar.lang_overrides (ns, person, status);

CREATE TABLE lar.lang_drafts (
  id text PRIMARY KEY,
  ns text NOT NULL,
  person text NOT NULL,
  intent_id text NOT NULL,
  lang text NOT NULL CHECK (lang IN ('de', 'en')),
  tv text NOT NULL CHECK (tv IN ('Sie', 'du', 'titles', 'contractions')),
  chip text NOT NULL,
  body text NOT NULL,
  audience text NOT NULL CHECK (audience IN ('private', 'one_to_one', 'shared', 'public')),
  register jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX lang_drafts_ns ON lar.lang_drafts (ns, person, created_at DESC);

ALTER TABLE lar.lang_people ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.lang_people
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.lang_intents ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.lang_intents
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.lang_overrides ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.lang_overrides
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.lang_drafts ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.lang_drafts
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.lang_people OWNER TO lar_migrate;
ALTER TABLE lar.lang_intents OWNER TO lar_migrate;
ALTER TABLE lar.lang_overrides OWNER TO lar_migrate;
ALTER TABLE lar.lang_drafts OWNER TO lar_migrate;

REVOKE ALL ON lar.lang_people FROM PUBLIC;
REVOKE ALL ON lar.lang_intents FROM PUBLIC;
REVOKE ALL ON lar.lang_overrides FROM PUBLIC;
REVOKE ALL ON lar.lang_drafts FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.lang_people TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.lang_intents TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.lang_overrides TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.lang_drafts TO lar_app, lar_worker;
GRANT SELECT ON lar.lang_people TO lar_backup;
GRANT SELECT ON lar.lang_intents TO lar_backup;
GRANT SELECT ON lar.lang_overrides TO lar_backup;
GRANT SELECT ON lar.lang_drafts TO lar_backup;
