-- S2.3 declared lanes and standing delegations.
-- Does not create 002 or 006 and does not edit 006_sched.
CREATE TABLE lar.lanes (
  lane_id text PRIMARY KEY,
  space_ref text NOT NULL,
  attribution text NOT NULL,
  ns text NOT NULL,
  allowed_tools text[] NOT NULL,
  declared_by text NOT NULL,
  declared_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz,
  revoked_at timestamptz,
  announce_event text
);

ALTER TABLE lar.lanes ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.lanes
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

CREATE TABLE lar.delegations (
  grant_id text PRIMARY KEY,
  ns text NOT NULL,
  sub text NOT NULL,
  status text NOT NULL CHECK (status IN ('active', 'revoked', 'expired')),
  body jsonb NOT NULL,
  expires_at timestamptz,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE lar.delegations ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.delegations
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns'));

-- True only for an active, unexpired, unrevoked grant of this ns and sub.
CREATE FUNCTION lar.act_scope_delegation(grant_id text, sub text, ns text)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = lar, pg_temp
AS $$
  SELECT EXISTS (
    SELECT 1
    FROM lar.delegations AS delegation
    WHERE delegation.grant_id = act_scope_delegation.grant_id
      AND delegation.ns = act_scope_delegation.ns
      AND delegation.sub = act_scope_delegation.sub
      AND delegation.status = 'active'
      AND delegation.revoked_at IS NULL
      AND (delegation.expires_at IS NULL OR delegation.expires_at > now())
  );
$$;

-- Signature lar.act_scope_valid looks up. The scope string is delegation:<grant_id>.
CREATE FUNCTION lar.act_scope_delegation(scope text, sub text, ns text, origin_jti text, act_exp timestamptz)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = lar, pg_temp
AS $$
DECLARE
  grant_id text;
BEGIN
  IF scope IS NULL OR sub IS NULL OR ns IS NULL OR origin_jti IS NULL OR act_exp IS NULL THEN
    RETURN false;
  END IF;
  IF act_exp <= now() THEN
    RETURN false;
  END IF;
  grant_id := substring(scope FROM '^delegation:(.+)$');
  IF grant_id IS NULL OR grant_id = '' THEN
    RETURN false;
  END IF;
  RETURN lar.act_scope_delegation(grant_id, sub, ns);
END;
$$;

ALTER TABLE lar.lanes OWNER TO lar_migrate;
ALTER TABLE lar.delegations OWNER TO lar_migrate;
ALTER FUNCTION lar.act_scope_delegation(text, text, text) OWNER TO lar_migrate;
ALTER FUNCTION lar.act_scope_delegation(text, text, text, text, timestamptz) OWNER TO lar_migrate;

REVOKE ALL ON lar.lanes FROM PUBLIC;
REVOKE ALL ON lar.delegations FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.act_scope_delegation(text, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.act_scope_delegation(text, text, text, text, timestamptz) FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON lar.lanes TO lar_app, lar_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.delegations TO lar_app, lar_worker;
GRANT SELECT ON lar.lanes TO lar_backup;
GRANT SELECT ON lar.delegations TO lar_backup;
GRANT EXECUTE ON FUNCTION lar.act_scope_delegation(text, text, text) TO lar_app, lar_worker;
GRANT EXECUTE ON FUNCTION lar.act_scope_delegation(text, text, text, text, timestamptz) TO lar_app, lar_worker;
