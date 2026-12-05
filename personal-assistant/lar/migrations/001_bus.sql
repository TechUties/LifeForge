-- BUS.1 event outbox. Floor alerts are not bus events and are not stored here.
-- lar.ns_visible is created before any policy. No default namespace.
CREATE SCHEMA IF NOT EXISTS lar;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_app') THEN
    CREATE ROLE lar_app NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_worker') THEN
    CREATE ROLE lar_worker NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_relay') THEN
    CREATE ROLE lar_relay NOLOGIN BYPASSRLS;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_backup') THEN
    CREATE ROLE lar_backup NOLOGIN BYPASSRLS;
  END IF;
END$$;

CREATE FUNCTION lar.ns_visible(row_ns text) RETURNS boolean
LANGUAGE sql
STABLE
AS $$
  SELECT row_ns = current_setting('lar.ns', true)
      OR row_ns = ANY (string_to_array(coalesce(current_setting('lar.ns_joint', true), ''), ','))
$$;

CREATE TABLE lar.events (
  id              text NOT NULL,
  type            text NOT NULL,
  source          text NOT NULL,
  subject         text,
  time            timestamptz NOT NULL,
  ns              text NOT NULL,
  run_id          text,
  seq             integer,
  idempotency_key text,
  privacy_class   text NOT NULL CHECK (privacy_class IN ('local_only','tailnet','cloud_ok')),
  sensitivity     text NOT NULL DEFAULT 'personal' CHECK (sensitivity IN ('public','personal','sensitive','secret')),
  envelope        jsonb NOT NULL,
  published_at    timestamptz,
  PRIMARY KEY (id, time)
) PARTITION BY RANGE (time);

CREATE TABLE lar.events_default PARTITION OF lar.events DEFAULT;

CREATE INDEX ON lar.events (run_id, seq);
CREATE INDEX ON lar.events (type, time DESC);
CREATE INDEX ON lar.events (published_at) WHERE published_at IS NULL;
CREATE INDEX ON lar.events (ns, time DESC);

ALTER TABLE lar.events ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.events USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));

CREATE TABLE lar.event_dedupe (
  ns         text NOT NULL,
  source     text NOT NULL,
  dedupe_key text NOT NULL,
  event_id   text NOT NULL UNIQUE,
  event_time timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ns, source, dedupe_key)
);

ALTER TABLE lar.event_dedupe ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.event_dedupe USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));

CREATE TABLE lar.origin_jti (
  jti         text NOT NULL,
  aud         text NOT NULL,
  ns          text NOT NULL,
  sub         text NOT NULL,
  iss         text NOT NULL CHECK (iss IN ('edge','owui')),
  verified_at timestamptz NOT NULL DEFAULT now(),
  exp         timestamptz NOT NULL,
  PRIMARY KEY (jti, aud)
);

ALTER TABLE lar.origin_jti ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.origin_jti USING (lar.ns_visible(ns)) WITH CHECK (ns = current_setting('lar.ns', true));

CREATE FUNCTION lar.act_scope_valid(scope text, sub text, ns text, origin_jti text, act_exp timestamptz)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = lar, pg_temp
AS $$
DECLARE
  ok boolean := false;
BEGIN
  IF scope IS NULL OR sub IS NULL OR ns IS NULL OR origin_jti IS NULL OR act_exp IS NULL THEN
    RETURN false;
  END IF;
  IF scope = 'turn' THEN
    SELECT EXISTS (
      SELECT 1
      FROM lar.events AS started
      WHERE started.type = 'lar.agent.run.started'
        AND started.ns = act_scope_valid.ns
        AND started.run_id IS NOT NULL
        AND started.envelope #>> '{data,origin_jti}' = act_scope_valid.origin_jti
        AND NOT EXISTS (
          SELECT 1
          FROM lar.events AS finished
          WHERE finished.type = 'lar.agent.run.finished'
            AND finished.ns = started.ns
            AND finished.run_id = started.run_id
        )
    ) INTO ok;
    IF ok THEN
      RETURN true;
    END IF;
    SELECT EXISTS (
      SELECT 1
      FROM lar.origin_jti AS origin
      WHERE origin.jti = act_scope_valid.origin_jti
        AND origin.ns = act_scope_valid.ns
        AND origin.sub = act_scope_valid.sub
        AND origin.iss IN ('edge', 'owui')
        AND now() <= act_scope_valid.act_exp
        AND act_scope_valid.act_exp <= origin.verified_at + interval '15 minutes'
    ) INTO ok;
    RETURN COALESCE(ok, false);
  END IF;
  IF scope LIKE 'delegation:%' THEN
    IF to_regprocedure('lar.act_scope_delegation(text,text,text,text,timestamp with time zone)') IS NOT NULL THEN
      EXECUTE 'SELECT lar.act_scope_delegation($1,$2,$3,$4,$5)'
        INTO ok
        USING scope, sub, ns, origin_jti, act_exp;
      RETURN COALESCE(ok, false);
    END IF;
    RETURN false;
  END IF;
  IF scope LIKE 'schedule:%' THEN
    IF to_regprocedure('lar.act_scope_schedule(text,text,text,text,timestamp with time zone)') IS NOT NULL THEN
      EXECUTE 'SELECT lar.act_scope_schedule($1,$2,$3,$4,$5)'
        INTO ok
        USING scope, sub, ns, origin_jti, act_exp;
      RETURN COALESCE(ok, false);
    END IF;
    RETURN false;
  END IF;
  RETURN false;
END;
$$;

CREATE FUNCTION lar.ensure_partitions() RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = lar, pg_temp
AS $$
DECLARE
  month_start date;
  cutoff date;
  part_from timestamptz;
  part_to timestamptz;
  part_name text;
  old_name text;
BEGIN
  cutoff := (date_trunc('month', now()) - interval '12 months')::date;
  FOR month_start IN
    SELECT gs::date
    FROM generate_series(
      date_trunc('month', now()),
      date_trunc('month', now()) + interval '3 months',
      interval '1 month'
    ) AS gs
  LOOP
    part_from := month_start::timestamptz;
    part_to := (month_start + interval '1 month')::timestamptz;
    part_name := 'events_' || to_char(month_start, 'YYYY_MM');
    IF to_regclass('lar.' || part_name) IS NULL THEN
      EXECUTE format(
        'CREATE TABLE lar.%I (LIKE lar.events INCLUDING DEFAULTS INCLUDING CONSTRAINTS)',
        part_name
      );
      EXECUTE format('ALTER TABLE lar.%I ADD PRIMARY KEY (id, time)', part_name);
      EXECUTE format(
        'INSERT INTO lar.%I SELECT * FROM lar.events_default WHERE time >= %L AND time < %L',
        part_name, part_from, part_to
      );
      EXECUTE format(
        'DELETE FROM lar.events_default WHERE time >= %L AND time < %L',
        part_from, part_to
      );
      EXECUTE format(
        'ALTER TABLE lar.events ATTACH PARTITION lar.%I FOR VALUES FROM (%L) TO (%L)',
        part_name, part_from, part_to
      );
    END IF;
  END LOOP;

  FOR old_name IN
    SELECT child.relname
    FROM pg_inherits AS inh
    JOIN pg_class AS child ON child.oid = inh.inhrelid
    JOIN pg_class AS parent ON parent.oid = inh.inhparent
    JOIN pg_namespace AS ns ON ns.oid = child.relnamespace
    WHERE ns.nspname = 'lar'
      AND parent.relname = 'events'
      AND child.relname ~ '^events_[0-9]{4}_[0-9]{2}$'
  LOOP
    IF to_date(substring(old_name FROM 8), 'YYYY_MM') < cutoff THEN
      EXECUTE format('DROP TABLE lar.%I', old_name);
    END IF;
  END LOOP;

  DELETE FROM lar.event_dedupe WHERE created_at < now() - interval '30 days';
  DELETE FROM lar.origin_jti WHERE verified_at < now() - interval '24 hours';

  IF to_regprocedure('lar.ensure_partitions_s8()') IS NOT NULL THEN
    PERFORM lar.ensure_partitions_s8();
  END IF;
END;
$$;

ALTER TABLE lar.events OWNER TO lar_migrate;
ALTER TABLE lar.events_default OWNER TO lar_migrate;
ALTER TABLE lar.event_dedupe OWNER TO lar_migrate;
ALTER TABLE lar.origin_jti OWNER TO lar_migrate;
ALTER FUNCTION lar.ns_visible(text) OWNER TO lar_migrate;
ALTER FUNCTION lar.act_scope_valid(text, text, text, text, timestamptz) OWNER TO lar_migrate;
ALTER FUNCTION lar.ensure_partitions() OWNER TO lar_migrate;

REVOKE ALL ON lar.events FROM PUBLIC;
REVOKE ALL ON lar.event_dedupe FROM PUBLIC;
REVOKE ALL ON lar.origin_jti FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.ns_visible(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.act_scope_valid(text, text, text, text, timestamptz) FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.ensure_partitions() FROM PUBLIC;

GRANT USAGE, CREATE ON SCHEMA lar TO lar_migrate;
GRANT USAGE ON SCHEMA lar TO lar_app, lar_worker, lar_relay, lar_backup;
GRANT SELECT, INSERT ON lar.events TO lar_app, lar_worker;
GRANT SELECT, UPDATE (published_at) ON lar.events TO lar_relay;
GRANT SELECT ON lar.events TO lar_backup;
GRANT SELECT, INSERT ON lar.event_dedupe TO lar_app, lar_worker;
GRANT SELECT ON lar.event_dedupe TO lar_backup;
GRANT SELECT, INSERT ON lar.origin_jti TO lar_app, lar_worker;
GRANT SELECT ON lar.origin_jti TO lar_backup;
GRANT EXECUTE ON FUNCTION lar.ns_visible(text) TO lar_app, lar_worker, lar_relay;
GRANT EXECUTE ON FUNCTION lar.act_scope_valid(text, text, text, text, timestamptz) TO lar_app, lar_worker;
GRANT EXECUTE ON FUNCTION lar.ensure_partitions() TO lar_relay;
