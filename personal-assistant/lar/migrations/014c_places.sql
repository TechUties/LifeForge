-- S10.4 places. Coordinates, SSIDs, and free-text labels stay in these rows.
-- Events carry place_id, kind, staleness, and status only.
CREATE TABLE lar.places (
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  place_id text NOT NULL,
  label text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('home', 'office', 'hospital', 'school', 'gym', 'other')),
  lat double precision NOT NULL,
  lon double precision NOT NULL,
  radius_m double precision NOT NULL,
  tz text NOT NULL,
  baseline_profile text,
  register_hint text CHECK (register_hint IS NULL OR register_hint = 'terse'),
  status text NOT NULL CHECK (status IN ('inferred', 'confirmed')),
  cluster_key text NOT NULL,
  pending_card_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  confirmed_at timestamptz,
  PRIMARY KEY (ns, place_id)
);

CREATE TABLE lar.place_visits (
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  visit_id text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('home', 'office', 'hospital', 'school', 'gym', 'other')),
  lat double precision NOT NULL,
  lon double precision NOT NULL,
  started_at timestamptz NOT NULL,
  ended_at timestamptz NOT NULL,
  source text NOT NULL CHECK (source IN ('dwell', 'calendar')),
  cluster_key text NOT NULL,
  PRIMARY KEY (ns, visit_id)
);

CREATE TABLE lar.place_presence (
  ns text NOT NULL PRIMARY KEY REFERENCES lar.namespaces (ns),
  enabled boolean NOT NULL DEFAULT true,
  active_place_id text,
  active_kind text CHECK (
    active_kind IS NULL OR active_kind IN ('home', 'office', 'hospital', 'school', 'gym', 'other')
  ),
  tz text,
  entered_at timestamptz,
  observed_at timestamptz,
  updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE lar.places ENABLE ROW LEVEL SECURITY;
ALTER TABLE lar.place_visits ENABLE ROW LEVEL SECURITY;
ALTER TABLE lar.place_presence ENABLE ROW LEVEL SECURITY;

CREATE POLICY ns_isolation ON lar.places
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));
CREATE POLICY ns_isolation ON lar.place_visits
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));
CREATE POLICY ns_isolation ON lar.place_presence
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.places OWNER TO lar_migrate;
ALTER TABLE lar.place_visits OWNER TO lar_migrate;
ALTER TABLE lar.place_presence OWNER TO lar_migrate;

REVOKE ALL ON lar.places FROM PUBLIC;
REVOKE ALL ON lar.place_visits FROM PUBLIC;
REVOKE ALL ON lar.place_presence FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON lar.places TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.place_visits TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.place_presence TO lar_app, lar_worker;

GRANT SELECT ON lar.places TO lar_backup;
GRANT SELECT ON lar.place_visits TO lar_backup;
GRANT SELECT ON lar.place_presence TO lar_backup;

REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.places FROM lar_backup;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.place_visits FROM lar_backup;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.place_presence FROM lar_backup;
