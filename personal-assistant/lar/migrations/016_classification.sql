-- CL.1 classification records. Span text is not stored. A session clearance cannot read a higher class.
-- lar.class_rank is new. This migration does not replace lar.ns_visible.
CREATE FUNCTION lar.class_rank(kind text) RETURNS integer
LANGUAGE sql
IMMUTABLE
AS $$
  SELECT CASE kind
    WHEN 'public' THEN 0
    WHEN 'personal' THEN 1
    WHEN 'sensitive' THEN 2
    WHEN 'secret' THEN 3
    ELSE NULL
  END
$$;

CREATE TABLE lar.class_records (
  id text PRIMARY KEY,
  ns text NOT NULL,
  span_id text NOT NULL,
  class text NOT NULL CHECK (class IN ('public', 'personal', 'sensitive', 'secret')),
  tags jsonb NOT NULL DEFAULT '[]'::jsonb,
  detector text NOT NULL,
  confidence double precision NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
  source_ref text,
  confirmed_class text CHECK (confirmed_class IS NULL OR confirmed_class IN ('public', 'personal', 'sensitive', 'secret')),
  confirmed_by text,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT class_not_below_confirmed CHECK (
    confirmed_class IS NULL OR lar.class_rank(class) >= lar.class_rank(confirmed_class)
  )
);

CREATE INDEX class_records_ns_class ON lar.class_records (ns, class);

ALTER TABLE lar.class_records ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.class_records
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));
CREATE POLICY clearance_ceiling ON lar.class_records
  AS RESTRICTIVE
  FOR SELECT
  USING (lar.class_rank(class) <= lar.class_rank(current_setting('lar.clearance', true)));

CREATE TABLE lar.class_source_days (
  id text PRIMARY KEY,
  ns text NOT NULL,
  source_ref text NOT NULL,
  day date NOT NULL,
  spans integer NOT NULL CHECK (spans >= 0),
  sensitive_or_secret integer NOT NULL CHECK (sensitive_or_secret >= 0),
  marked_sensitive boolean NOT NULL DEFAULT false,
  UNIQUE (ns, source_ref, day)
);

ALTER TABLE lar.class_source_days ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.class_source_days
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

CREATE TABLE lar.class_quarantine (
  id text PRIMARY KEY,
  ns text NOT NULL,
  source_ref text NOT NULL,
  reason text NOT NULL CHECK (reason IN ('unknown_sender_secret')),
  created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE lar.class_quarantine ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.class_quarantine
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.class_records OWNER TO lar_migrate;
ALTER TABLE lar.class_source_days OWNER TO lar_migrate;
ALTER TABLE lar.class_quarantine OWNER TO lar_migrate;
ALTER FUNCTION lar.class_rank(text) OWNER TO lar_migrate;

REVOKE ALL ON lar.class_records FROM PUBLIC;
REVOKE ALL ON lar.class_source_days FROM PUBLIC;
REVOKE ALL ON lar.class_quarantine FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.class_rank(text) FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.class_records TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.class_source_days TO lar_app, lar_worker;
GRANT SELECT, INSERT ON lar.class_quarantine TO lar_app, lar_worker;
GRANT SELECT ON lar.class_records TO lar_backup;
GRANT SELECT ON lar.class_source_days TO lar_backup;
GRANT SELECT ON lar.class_quarantine TO lar_backup;
GRANT EXECUTE ON FUNCTION lar.class_rank(text) TO lar_app, lar_worker, lar_backup;
