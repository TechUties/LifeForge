-- S12.1 shutdown handoff. Summary text lives on these rows, not in lar.events.
-- Does not edit 006_sched. Does not create lar.ns_visible.
CREATE TABLE lar.scheduler_checkpoints (
  id text NOT NULL,
  ns text NOT NULL,
  pending jsonb NOT NULL,
  leased jsonb NOT NULL,
  retry jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id, ns)
);

CREATE INDEX scheduler_checkpoints_ns ON lar.scheduler_checkpoints (ns, created_at DESC);

ALTER TABLE lar.scheduler_checkpoints ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.scheduler_checkpoints
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

CREATE TABLE lar.handoff_notes (
  id text NOT NULL,
  ns text NOT NULL,
  reason text NOT NULL CHECK (reason IN (
    'SIGTERM', 'host_shutdown', 'update', 'oom', 'floor_freeze', 'crash'
  )),
  clean boolean NOT NULL,
  note jsonb NOT NULL,
  mid_thought text,
  thread_text jsonb NOT NULL DEFAULT '{}'::jsonb,
  card_title text,
  outbox_ids text[] NOT NULL DEFAULT '{}',
  review jsonb,
  started_at timestamptz,
  completed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (id, ns)
);

CREATE INDEX handoff_notes_ns_created ON lar.handoff_notes (ns, created_at DESC);

ALTER TABLE lar.handoff_notes ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.handoff_notes
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.scheduler_checkpoints OWNER TO lar_migrate;
ALTER TABLE lar.handoff_notes OWNER TO lar_migrate;

REVOKE ALL ON lar.scheduler_checkpoints FROM PUBLIC;
REVOKE ALL ON lar.handoff_notes FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.scheduler_checkpoints TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.handoff_notes TO lar_app, lar_worker;
GRANT SELECT ON lar.scheduler_checkpoints TO lar_backup;
GRANT SELECT ON lar.handoff_notes TO lar_backup;
