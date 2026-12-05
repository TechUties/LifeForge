-- S5.1 scheduler, interruption record, and budget ledger.
-- confirmed_by is written only inside the confirm handler, which sets
-- lar.trigger_confirm to the trigger id for that transaction.
-- lar.model_posteriors is a system table (no ns). S5.4 reads it later.
CREATE TABLE lar.triggers (
  id text PRIMARY KEY,
  ns text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('cron', 'deadline', 'event', 'state', 'routine')),
  spec jsonb NOT NULL DEFAULT '{}'::jsonb,
  enabled boolean NOT NULL DEFAULT true,
  confirmed_by text,
  confirmed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  last_fired_at timestamptz
);

CREATE INDEX triggers_ns ON lar.triggers (ns);

ALTER TABLE lar.triggers ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.triggers
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

CREATE TABLE lar.tasks (
  task_id text PRIMARY KEY,
  ns text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('brief', 'reminder', 'deep_work', 'check', 'followup')),
  origin text NOT NULL,
  priority double precision NOT NULL DEFAULT 0,
  deadline timestamptz,
  deadline_hard boolean NOT NULL DEFAULT false,
  est_cost_eur double precision,
  est_minutes double precision,
  route_hint text,
  privacy_class text CHECK (privacy_class IS NULL OR privacy_class IN ('local_only', 'tailnet', 'cloud_ok')),
  status text NOT NULL CHECK (status IN ('queued', 'running', 'waiting_owner', 'done', 'failed', 'cancelled')),
  attempts integer NOT NULL DEFAULT 0,
  max_attempts integer NOT NULL DEFAULT 3,
  not_before timestamptz,
  trigger_id text,
  run_id text,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX tasks_ns_status ON lar.tasks (ns, status);

ALTER TABLE lar.tasks ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.tasks
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

CREATE TABLE lar.deliveries (
  id text PRIMARY KEY,
  ns text NOT NULL,
  task_id text,
  score double precision,
  features jsonb NOT NULL DEFAULT '{}'::jsonb,
  decision text NOT NULL CHECK (decision IN ('push', 'digest', 'silent')),
  outcome text CHECK (outcome IS NULL OR outcome IN ('acted', 'opened', 'dismissed', 'ignored')),
  ts timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX deliveries_ns_ts ON lar.deliveries (ns, ts DESC);

ALTER TABLE lar.deliveries ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.deliveries
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

CREATE TABLE lar.budget_ledger (
  period text NOT NULL,
  ns text NOT NULL,
  envelope_id text NOT NULL,
  route text NOT NULL,
  spent_eur double precision NOT NULL DEFAULT 0,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (period, ns, envelope_id, route)
);

ALTER TABLE lar.budget_ledger ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.budget_ledger
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

CREATE TABLE lar.model_posteriors (
  task_type text NOT NULL,
  model text NOT NULL,
  alpha double precision NOT NULL,
  beta double precision NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (task_type, model)
);

CREATE FUNCTION lar.triggers_confirm_guard() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.confirmed_by IS NOT NULL OR NEW.confirmed_at IS NOT NULL THEN
      IF current_setting('lar.trigger_confirm', true) IS DISTINCT FROM NEW.id THEN
        RAISE EXCEPTION 'trigger_confirm_guard';
      END IF;
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.confirmed_by IS DISTINCT FROM OLD.confirmed_by
     OR NEW.confirmed_at IS DISTINCT FROM OLD.confirmed_at THEN
    IF current_setting('lar.trigger_confirm', true) IS DISTINCT FROM NEW.id THEN
      RAISE EXCEPTION 'trigger_confirm_guard';
    END IF;
  END IF;
  RETURN NEW;
END;
$$;

CREATE TRIGGER triggers_confirm_guard
  BEFORE INSERT OR UPDATE ON lar.triggers
  FOR EACH ROW
  EXECUTE FUNCTION lar.triggers_confirm_guard();

-- True only for an enabled trigger whose confirmed_by is this sub.
CREATE FUNCTION lar.act_scope_schedule(trigger_id text, sub text, ns text)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = lar, pg_temp
AS $$
  SELECT EXISTS (
    SELECT 1
    FROM lar.triggers AS trig
    WHERE trig.id = act_scope_schedule.trigger_id
      AND trig.ns = act_scope_schedule.ns
      AND trig.enabled
      AND trig.confirmed_by = act_scope_schedule.sub
  );
$$;

-- Signature lar.act_scope_valid looks up. The scope string is schedule:<trigger_id>.
CREATE FUNCTION lar.act_scope_schedule(scope text, sub text, ns text, origin_jti text, act_exp timestamptz)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = lar, pg_temp
AS $$
DECLARE
  trigger_id text;
BEGIN
  IF scope IS NULL OR sub IS NULL OR ns IS NULL OR origin_jti IS NULL OR act_exp IS NULL THEN
    RETURN false;
  END IF;
  IF act_exp <= now() THEN
    RETURN false;
  END IF;
  trigger_id := substring(scope FROM '^schedule:(.+)$');
  IF trigger_id IS NULL OR trigger_id = '' THEN
    RETURN false;
  END IF;
  RETURN lar.act_scope_schedule(trigger_id, sub, ns);
END;
$$;

ALTER TABLE lar.triggers OWNER TO lar_migrate;
ALTER TABLE lar.tasks OWNER TO lar_migrate;
ALTER TABLE lar.deliveries OWNER TO lar_migrate;
ALTER TABLE lar.budget_ledger OWNER TO lar_migrate;
ALTER TABLE lar.model_posteriors OWNER TO lar_migrate;
ALTER FUNCTION lar.triggers_confirm_guard() OWNER TO lar_migrate;
ALTER FUNCTION lar.act_scope_schedule(text, text, text) OWNER TO lar_migrate;
ALTER FUNCTION lar.act_scope_schedule(text, text, text, text, timestamptz) OWNER TO lar_migrate;

REVOKE ALL ON lar.triggers FROM PUBLIC;
REVOKE ALL ON lar.tasks FROM PUBLIC;
REVOKE ALL ON lar.deliveries FROM PUBLIC;
REVOKE ALL ON lar.budget_ledger FROM PUBLIC;
REVOKE ALL ON lar.model_posteriors FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.triggers_confirm_guard() FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.act_scope_schedule(text, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.act_scope_schedule(text, text, text, text, timestamptz) FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON lar.triggers TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.tasks TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.deliveries TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.budget_ledger TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.model_posteriors TO lar_app, lar_worker;
GRANT SELECT ON lar.triggers TO lar_backup;
GRANT SELECT ON lar.tasks TO lar_backup;
GRANT SELECT ON lar.deliveries TO lar_backup;
GRANT SELECT ON lar.budget_ledger TO lar_backup;
GRANT SELECT ON lar.model_posteriors TO lar_backup;
GRANT EXECUTE ON FUNCTION lar.triggers_confirm_guard() TO lar_app, lar_worker;
GRANT EXECUTE ON FUNCTION lar.act_scope_schedule(text, text, text) TO lar_app, lar_worker;
GRANT EXECUTE ON FUNCTION lar.act_scope_schedule(text, text, text, text, timestamptz) TO lar_app, lar_worker;
