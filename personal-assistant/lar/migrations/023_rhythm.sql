-- S13.2 rhythm. Own-writing signals and owner paint live here.
-- Card text stays on lar.rhythm_suggestions. Events stay content-free.
-- This migration does not create lar.ns_visible and does not touch 008a, 011, 015, or 021.
CREATE TABLE lar.rhythm_observations (
  id text PRIMARY KEY,
  ns text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('length', 'decision', 'error', 'latency')),
  dow smallint NOT NULL CHECK (dow BETWEEN 0 AND 6),
  hour smallint NOT NULL CHECK (hour BETWEEN 0 AND 23),
  value double precision NOT NULL,
  observed_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX rhythm_observations_ns ON lar.rhythm_observations (ns, observed_at);

CREATE TABLE lar.rhythm_cells (
  id text PRIMARY KEY,
  ns text NOT NULL,
  version integer NOT NULL CHECK (version >= 1),
  dow smallint NOT NULL CHECK (dow BETWEEN 0 AND 6),
  hour smallint NOT NULL CHECK (hour BETWEEN 0 AND 23),
  focus_score double precision NOT NULL,
  band text NOT NULL CHECK (band IN ('high_focus', 'steady', 'low')),
  source text NOT NULL CHECK (source IN ('owner')),
  status text NOT NULL CHECK (status IN ('proposed', 'active', 'superseded', 'rejected')),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX rhythm_cells_open
  ON lar.rhythm_cells (ns, version, dow, hour)
  WHERE status IN ('proposed', 'active');

CREATE INDEX rhythm_cells_ns ON lar.rhythm_cells (ns, status, version);

CREATE TABLE lar.rhythm_suggestions (
  id text PRIMARY KEY,
  ns text NOT NULL,
  status text NOT NULL CHECK (status IN ('withheld', 'proposed', 'confirmed', 'rejected')),
  reason text CHECK (reason IN ('insufficient_history', 'no_decision_signal')),
  dow_start smallint,
  dow_end smallint,
  hour_start smallint,
  hour_end smallint,
  focus_score double precision,
  card_text text,
  proposal_ids text[] NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX rhythm_suggestions_ns ON lar.rhythm_suggestions (ns, created_at DESC);

ALTER TABLE lar.rhythm_observations ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.rhythm_observations
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.rhythm_cells ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.rhythm_cells
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.rhythm_suggestions ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.rhythm_suggestions
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.rhythm_observations OWNER TO lar_migrate;
ALTER TABLE lar.rhythm_cells OWNER TO lar_migrate;
ALTER TABLE lar.rhythm_suggestions OWNER TO lar_migrate;

REVOKE ALL ON lar.rhythm_observations FROM PUBLIC;
REVOKE ALL ON lar.rhythm_cells FROM PUBLIC;
REVOKE ALL ON lar.rhythm_suggestions FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.rhythm_observations TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.rhythm_cells TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.rhythm_suggestions TO lar_app, lar_worker;
GRANT SELECT ON lar.rhythm_observations TO lar_backup;
GRANT SELECT ON lar.rhythm_cells TO lar_backup;
GRANT SELECT ON lar.rhythm_suggestions TO lar_backup;
