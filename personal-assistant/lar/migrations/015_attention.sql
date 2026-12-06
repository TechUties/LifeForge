-- S10.5 attention. Reason prose stays on these rows and on lar.activity.
-- Events carry state enums, ids, and timestamps. Coordinates are not stored here.
CREATE TABLE lar.attention_state (
  ns text NOT NULL PRIMARY KEY REFERENCES lar.namespaces (ns),
  state text NOT NULL CHECK (state IN ('idle', 'focused-on-task', 'in-deep-work', 'awaiting-user')),
  source text NOT NULL CHECK (source IN ('manual', 'inferred')),
  since timestamptz NOT NULL,
  until timestamptz,
  reason text,
  reason_code text,
  quiet_routing boolean NOT NULL DEFAULT false,
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE lar.attention_signal (
  ns text NOT NULL PRIMARY KEY REFERENCES lar.namespaces (ns),
  needs_you_open boolean NOT NULL DEFAULT false,
  needs_you_card_id text,
  owner_active_at timestamptz,
  thread_id text,
  thread_since timestamptz,
  calendar_focus boolean NOT NULL DEFAULT false,
  calendar_focus_until timestamptz,
  deep_work_session boolean NOT NULL DEFAULT false,
  focus_score double precision,
  deep_work_job_open boolean NOT NULL DEFAULT false,
  active_task boolean NOT NULL DEFAULT false,
  active_task_id text,
  session_ended boolean NOT NULL DEFAULT false,
  place_confirmed boolean NOT NULL DEFAULT false,
  place_kind text,
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE lar.attention_notice (
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  notice_id text NOT NULL,
  line text NOT NULL,
  sensitivity text NOT NULL CHECK (sensitivity IN ('public', 'personal', 'sensitive', 'secret')),
  disposition text NOT NULL CHECK (disposition IN ('queue', 'interrupt', 'bundle', 'push')),
  card_id text,
  kind text,
  created_at timestamptz NOT NULL DEFAULT now(),
  released_at timestamptz,
  PRIMARY KEY (ns, notice_id)
);

ALTER TABLE lar.attention_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE lar.attention_signal ENABLE ROW LEVEL SECURITY;
ALTER TABLE lar.attention_notice ENABLE ROW LEVEL SECURITY;

CREATE POLICY ns_isolation ON lar.attention_state
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));
CREATE POLICY ns_isolation ON lar.attention_signal
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));
CREATE POLICY ns_isolation ON lar.attention_notice
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.attention_state OWNER TO lar_migrate;
ALTER TABLE lar.attention_signal OWNER TO lar_migrate;
ALTER TABLE lar.attention_notice OWNER TO lar_migrate;

REVOKE ALL ON lar.attention_state FROM PUBLIC;
REVOKE ALL ON lar.attention_signal FROM PUBLIC;
REVOKE ALL ON lar.attention_notice FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON lar.attention_state TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.attention_signal TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.attention_notice TO lar_app, lar_worker;

GRANT SELECT ON lar.attention_state TO lar_backup;
GRANT SELECT ON lar.attention_signal TO lar_backup;
GRANT SELECT ON lar.attention_notice TO lar_backup;

REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.attention_state FROM lar_backup;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.attention_signal FROM lar_backup;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON lar.attention_notice FROM lar_backup;
