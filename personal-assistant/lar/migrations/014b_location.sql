-- S10.3 last-known location. Sensitive. One row per device. No track history.
-- Place baselines are owner-recorded. A fix does not insert them.
CREATE TABLE lar.location_grants (
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  device_id text NOT NULL,
  granted_at timestamptz NOT NULL,
  revoked_at timestamptz,
  PRIMARY KEY (ns, device_id)
);

CREATE TABLE lar.location_state (
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  device_id text NOT NULL,
  lat double precision NOT NULL,
  lon double precision NOT NULL,
  accuracy_m double precision NOT NULL,
  source text NOT NULL CHECK (source IN ('gps', 'wifi', 'ip', 'manual')),
  observed_at timestamptz NOT NULL,
  place_id text,
  staleness_window_s integer NOT NULL CHECK (staleness_window_s IN (1200, 2700)),
  sensitivity text NOT NULL DEFAULT 'sensitive' CHECK (sensitivity = 'sensitive'),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ns, device_id)
);

CREATE TABLE lar.location_place_baselines (
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  place_id text NOT NULL,
  baseline_profile text NOT NULL,
  PRIMARY KEY (ns, place_id)
);

CREATE TABLE lar.location_shifts (
  ns text NOT NULL PRIMARY KEY REFERENCES lar.namespaces (ns),
  device_id text NOT NULL,
  place_id text NOT NULL,
  baseline_profile text NOT NULL,
  started_at timestamptz NOT NULL,
  ends_at timestamptz NOT NULL
);

ALTER TABLE lar.location_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE lar.location_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE lar.location_place_baselines ENABLE ROW LEVEL SECURITY;
ALTER TABLE lar.location_shifts ENABLE ROW LEVEL SECURITY;

CREATE POLICY ns_isolation ON lar.location_grants
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));
CREATE POLICY ns_isolation ON lar.location_state
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));
CREATE POLICY ns_isolation ON lar.location_place_baselines
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));
CREATE POLICY ns_isolation ON lar.location_shifts
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.location_grants OWNER TO lar_migrate;
ALTER TABLE lar.location_state OWNER TO lar_migrate;
ALTER TABLE lar.location_place_baselines OWNER TO lar_migrate;
ALTER TABLE lar.location_shifts OWNER TO lar_migrate;

REVOKE ALL ON lar.location_grants FROM PUBLIC;
REVOKE ALL ON lar.location_state FROM PUBLIC;
REVOKE ALL ON lar.location_place_baselines FROM PUBLIC;
REVOKE ALL ON lar.location_shifts FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON lar.location_grants TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.location_state TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.location_place_baselines TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.location_shifts TO lar_app, lar_worker;

GRANT SELECT ON lar.location_grants TO lar_backup;
GRANT SELECT ON lar.location_state TO lar_backup;
GRANT SELECT ON lar.location_place_baselines TO lar_backup;
GRANT SELECT ON lar.location_shifts TO lar_backup;

REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.location_grants FROM lar_backup;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.location_state FROM lar_backup;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.location_place_baselines FROM lar_backup;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.location_shifts FROM lar_backup;
