-- S13.6 scenario simulation. Narratives stay on the row and the card.
-- Events carry ids, enums, and counts. This migration does not create lar.ns_visible.
-- Does not touch 006, 015, 021, or 022. applied is false for every row.
CREATE TABLE lar.simulation_settings (
  ns text NOT NULL PRIMARY KEY,
  impact_threshold double precision NOT NULL DEFAULT 1000,
  risk_tolerance double precision NOT NULL DEFAULT 0.15,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (impact_threshold >= 0),
  CHECK (risk_tolerance >= 0 AND risk_tolerance <= 1)
);

CREATE TABLE lar.simulations (
  id text PRIMARY KEY,
  ns text NOT NULL,
  proposal_id text,
  plan_type text NOT NULL,
  plan_summary text NOT NULL,
  horizon text NOT NULL,
  route text NOT NULL,
  status text NOT NULL CHECK (status IN ('completed', 'dismissed', 'skipped_urgency')),
  branch_count integer NOT NULL,
  worst_branch_index integer,
  confidence text CHECK (confidence IS NULL OR confidence IN ('low', 'medium', 'high')),
  inputs jsonb NOT NULL,
  result jsonb NOT NULL,
  card jsonb NOT NULL,
  notes jsonb NOT NULL DEFAULT '[]'::jsonb,
  dissent_id text,
  applied boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (applied = false),
  CHECK (
    (branch_count = 0 AND status IN ('skipped_urgency', 'dismissed') AND worst_branch_index IS NULL)
    OR (branch_count IN (2, 3) AND status IN ('completed', 'dismissed')
        AND worst_branch_index IS NOT NULL AND worst_branch_index >= 0 AND worst_branch_index < branch_count)
  )
);

CREATE INDEX simulations_ns ON lar.simulations (ns, created_at DESC);
CREATE INDEX simulations_ns_proposal ON lar.simulations (ns, proposal_id);

ALTER TABLE lar.simulation_settings ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.simulation_settings
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.simulations ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.simulations
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.simulation_settings OWNER TO lar_migrate;
ALTER TABLE lar.simulations OWNER TO lar_migrate;

REVOKE ALL ON lar.simulation_settings FROM PUBLIC;
REVOKE ALL ON lar.simulations FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE ON lar.simulation_settings TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE ON lar.simulations TO lar_app, lar_worker;
GRANT SELECT ON lar.simulation_settings TO lar_backup;
GRANT SELECT ON lar.simulations TO lar_backup;
