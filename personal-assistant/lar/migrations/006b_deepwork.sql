-- S5.2 deep-work jobs and critiques. Does not create lar.model_posteriors.
-- Does not edit 006_sched. deadline_hard on lar.tasks stays false unless the
-- confirm handler sets lar.deadline_confirm to that task id. Urgency is not a writer.
CREATE TABLE lar.deep_work_jobs (
  job_id text PRIMARY KEY,
  ns text NOT NULL,
  standing boolean NOT NULL DEFAULT false,
  route_hint text,
  privacy_class text,
  rounds integer NOT NULL DEFAULT 0,
  max_rounds integer NOT NULL DEFAULT 3,
  stop_score double precision NOT NULL DEFAULT 0.8,
  budget_cap_eur double precision,
  est_cost_eur double precision,
  spent_eur double precision NOT NULL DEFAULT 0,
  status text NOT NULL CHECK (status IN (
    'proposed', 'drafting', 'critiquing', 'ready', 'waiting_owner', 'abandoned', 'stopped'
  )),
  proposal_id text,
  best_draft_ref text,
  best_score double precision,
  checkpoint_id text,
  stop_reason text,
  card_id text,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX deep_work_jobs_ns ON lar.deep_work_jobs (ns);

ALTER TABLE lar.deep_work_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.deep_work_jobs
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

CREATE TABLE lar.deep_work_critiques (
  critique_id text PRIMARY KEY,
  ns text NOT NULL,
  job_id text NOT NULL,
  draft_version integer NOT NULL,
  score double precision,
  open boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX deep_work_critiques_ns ON lar.deep_work_critiques (ns, job_id);

ALTER TABLE lar.deep_work_critiques ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.deep_work_critiques
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

CREATE FUNCTION lar.tasks_deadline_guard() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF NEW.deadline_hard IS NOT TRUE THEN
    RETURN NEW;
  END IF;
  IF TG_OP = 'UPDATE' AND OLD.deadline_hard IS TRUE THEN
    RETURN NEW;
  END IF;
  IF current_setting('lar.deadline_confirm', true) IS DISTINCT FROM NEW.task_id THEN
    RAISE EXCEPTION 'deadline_confirm_guard';
  END IF;
  RETURN NEW;
END;
$$;

CREATE TRIGGER tasks_deadline_guard
  BEFORE INSERT OR UPDATE ON lar.tasks
  FOR EACH ROW
  EXECUTE FUNCTION lar.tasks_deadline_guard();

ALTER TABLE lar.deep_work_jobs OWNER TO lar_migrate;
ALTER TABLE lar.deep_work_critiques OWNER TO lar_migrate;
ALTER FUNCTION lar.tasks_deadline_guard() OWNER TO lar_migrate;

REVOKE ALL ON lar.deep_work_jobs FROM PUBLIC;
REVOKE ALL ON lar.deep_work_critiques FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.tasks_deadline_guard() FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON lar.deep_work_jobs TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.deep_work_critiques TO lar_app, lar_worker;
GRANT SELECT ON lar.deep_work_jobs TO lar_backup;
GRANT SELECT ON lar.deep_work_critiques TO lar_backup;
GRANT EXECUTE ON FUNCTION lar.tasks_deadline_guard() TO lar_app, lar_worker;
