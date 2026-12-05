-- S8.1 system tables. health_samples and diagnoses are on the system-table
-- list and have no ns column. This file does not redefine lar.ensure_partitions();
-- that function already calls lar.ensure_partitions_s8() when it exists.
-- Raw rows live in daily partitions. Five-minute rollups are grain = 'rollup'
-- and are moved to the default partition before an old daily partition is dropped.

CREATE TABLE lar.health_samples (
  ts timestamptz NOT NULL,
  metric text NOT NULL,
  labels jsonb NOT NULL DEFAULT '{}'::jsonb,
  value double precision NOT NULL,
  unit text NOT NULL,
  grain text NOT NULL DEFAULT 'raw' CHECK (grain IN ('raw', 'rollup')),
  PRIMARY KEY (ts, metric, labels, grain)
) PARTITION BY RANGE (ts);

CREATE TABLE lar.health_samples_default PARTITION OF lar.health_samples DEFAULT;

CREATE INDEX health_samples_metric_ts ON lar.health_samples (metric, ts DESC);

CREATE TABLE lar.diagnoses (
  diagnosis_id text PRIMARY KEY,
  opened_at timestamptz NOT NULL,
  closed_at timestamptz,
  severity text NOT NULL CHECK (severity IN ('warn', 'crit')),
  record jsonb NOT NULL
);

CREATE INDEX diagnoses_opened ON lar.diagnoses (opened_at DESC);

CREATE FUNCTION lar.ensure_partitions_s8() RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = lar, pg_temp
AS $$
DECLARE
  day_start date;
  part_from timestamptz;
  part_to timestamptz;
  part_name text;
  old_name text;
  part_day date;
BEGIN
  FOR day_start IN
    SELECT gs::date
    FROM generate_series(
      date_trunc('day', now()),
      date_trunc('day', now()) + interval '7 days',
      interval '1 day'
    ) AS gs
  LOOP
    part_from := day_start::timestamptz;
    part_to := (day_start + 1)::timestamptz;
    part_name := 'health_samples_' || to_char(day_start, 'YYYY_MM_DD');
    IF to_regclass('lar.' || part_name) IS NULL THEN
      EXECUTE format(
        'CREATE TABLE lar.%I (LIKE lar.health_samples INCLUDING DEFAULTS INCLUDING CONSTRAINTS)',
        part_name
      );
      EXECUTE format(
        'ALTER TABLE lar.%I ADD PRIMARY KEY (ts, metric, labels, grain)',
        part_name
      );
      EXECUTE format(
        'INSERT INTO lar.%I SELECT * FROM lar.health_samples_default WHERE ts >= %L AND ts < %L',
        part_name, part_from, part_to
      );
      EXECUTE format(
        'DELETE FROM lar.health_samples_default WHERE ts >= %L AND ts < %L',
        part_from, part_to
      );
      EXECUTE format(
        'ALTER TABLE lar.health_samples ATTACH PARTITION lar.%I FOR VALUES FROM (%L) TO (%L)',
        part_name, part_from, part_to
      );
    END IF;
  END LOOP;

  DROP TABLE IF EXISTS s8_raw;
  CREATE TEMP TABLE s8_raw ON COMMIT DROP AS
  SELECT
    to_timestamp(floor(extract(epoch FROM ts) / 300) * 300) AS ts,
    metric,
    labels,
    avg(value)::double precision AS value,
    min(unit) AS unit
  FROM lar.health_samples
  WHERE grain = 'raw'
    AND ts < now() - interval '48 hours'
  GROUP BY 1, 2, 3;

  INSERT INTO lar.health_samples (ts, metric, labels, value, unit, grain)
  SELECT ts, metric, labels, value, unit, 'rollup'
  FROM s8_raw
  ON CONFLICT (ts, metric, labels, grain)
  DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;

  DELETE FROM lar.health_samples
  WHERE grain = 'raw'
    AND ts < now() - interval '48 hours';

  FOR old_name IN
    SELECT child.relname
    FROM pg_inherits AS inh
    JOIN pg_class AS child ON child.oid = inh.inhrelid
    JOIN pg_class AS parent ON parent.oid = inh.inhparent
    JOIN pg_namespace AS ns ON ns.oid = child.relnamespace
    WHERE ns.nspname = 'lar'
      AND parent.relname = 'health_samples'
      AND child.relname ~ '^health_samples_[0-9]{4}_[0-9]{2}_[0-9]{2}$'
  LOOP
    part_day := to_date(substring(old_name FROM '([0-9]{4}_[0-9]{2}_[0-9]{2})'), 'YYYY_MM_DD');
    IF (part_day + interval '1 day') <= (now() - interval '48 hours') THEN
      DROP TABLE IF EXISTS s8_keep;
      EXECUTE format(
        'CREATE TEMP TABLE s8_keep ON COMMIT DROP AS SELECT ts, metric, labels, value, unit, grain FROM lar.%I WHERE grain = %L',
        old_name, 'rollup'
      );
      EXECUTE format('DROP TABLE lar.%I', old_name);
      INSERT INTO lar.health_samples (ts, metric, labels, value, unit, grain)
      SELECT ts, metric, labels, value, unit, grain FROM s8_keep
      ON CONFLICT (ts, metric, labels, grain) DO NOTHING;
      DROP TABLE IF EXISTS s8_keep;
    END IF;
  END LOOP;

  DELETE FROM lar.health_samples
  WHERE grain = 'rollup'
    AND ts < now() - interval '30 days';
END;
$$;

ALTER TABLE lar.health_samples OWNER TO lar_migrate;
ALTER TABLE lar.health_samples_default OWNER TO lar_migrate;
ALTER TABLE lar.diagnoses OWNER TO lar_migrate;
ALTER FUNCTION lar.ensure_partitions_s8() OWNER TO lar_migrate;

REVOKE ALL ON lar.health_samples FROM PUBLIC;
REVOKE ALL ON lar.diagnoses FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.ensure_partitions_s8() FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON lar.health_samples TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.diagnoses TO lar_app, lar_worker;
GRANT SELECT ON lar.health_samples TO lar_backup;
GRANT SELECT ON lar.diagnoses TO lar_backup;
GRANT EXECUTE ON FUNCTION lar.ensure_partitions_s8() TO lar_app, lar_worker, lar_relay;
