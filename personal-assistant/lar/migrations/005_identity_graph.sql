-- S4.3 identities and relationship edges.
-- An external identifier is written only inside a confirmed transaction
-- (lar.identity_confirm = confirmed). A persona edge becomes active only
-- inside a confirmed transaction (lar.edge_confirm = confirmed). A change
-- to an edge inserts version n+1; the previous row is only marked superseded.
CREATE TABLE lar.identities (
  principal_id text NOT NULL,
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  tailnet_login text,
  pocket_id_sub text,
  owui_user_id text,
  ntfy_topic text,
  emails text[] NOT NULL DEFAULT '{}',
  phones text[] NOT NULL DEFAULT '{}',
  devices jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (ns, principal_id)
);

CREATE UNIQUE INDEX identities_tailnet_login
  ON lar.identities (ns, tailnet_login)
  WHERE tailnet_login IS NOT NULL;

CREATE UNIQUE INDEX identities_pocket_id_sub
  ON lar.identities (ns, pocket_id_sub)
  WHERE pocket_id_sub IS NOT NULL;

CREATE UNIQUE INDEX identities_owui_user_id
  ON lar.identities (ns, owui_user_id)
  WHERE owui_user_id IS NOT NULL;

CREATE UNIQUE INDEX identities_ntfy_topic
  ON lar.identities (ns, ntfy_topic)
  WHERE ntfy_topic IS NOT NULL;

CREATE FUNCTION lar.identity_link_guard() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF (
      NEW.tailnet_login IS NOT NULL
      OR NEW.pocket_id_sub IS NOT NULL
      OR NEW.owui_user_id IS NOT NULL
      OR NEW.ntfy_topic IS NOT NULL
      OR coalesce(cardinality(NEW.emails), 0) > 0
      OR coalesce(cardinality(NEW.phones), 0) > 0
      OR coalesce(NEW.devices, '{}'::jsonb) <> '{}'::jsonb
    ) AND current_setting('lar.identity_confirm', true) IS DISTINCT FROM 'confirmed'
    THEN
      RAISE EXCEPTION 'identity_link_needs_confirm';
    END IF;
    RETURN NEW;
  END IF;

  IF NEW.principal_id IS DISTINCT FROM OLD.principal_id
     OR NEW.ns IS DISTINCT FROM OLD.ns
     OR NEW.created_at IS DISTINCT FROM OLD.created_at
  THEN
    RAISE EXCEPTION 'identity_immutable';
  END IF;

  IF NEW.tailnet_login IS DISTINCT FROM OLD.tailnet_login
     OR NEW.pocket_id_sub IS DISTINCT FROM OLD.pocket_id_sub
     OR NEW.owui_user_id IS DISTINCT FROM OLD.owui_user_id
     OR NEW.ntfy_topic IS DISTINCT FROM OLD.ntfy_topic
     OR NEW.emails IS DISTINCT FROM OLD.emails
     OR NEW.phones IS DISTINCT FROM OLD.phones
     OR NEW.devices IS DISTINCT FROM OLD.devices
  THEN
    IF current_setting('lar.identity_confirm', true) IS DISTINCT FROM 'confirmed' THEN
      RAISE EXCEPTION 'identity_link_needs_confirm';
    END IF;
  END IF;
  RETURN NEW;
END;
$$;

CREATE TRIGGER identity_link_guard
  BEFORE INSERT OR UPDATE ON lar.identities
  FOR EACH ROW
  EXECUTE FUNCTION lar.identity_link_guard();

ALTER TABLE lar.identities ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.identities
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

CREATE TABLE lar.relationship_edges (
  id text PRIMARY KEY,
  ns text NOT NULL REFERENCES lar.namespaces (ns),
  version integer NOT NULL CHECK (version >= 1),
  lineage_id text NOT NULL,
  from_principal text NOT NULL DEFAULT 'owner',
  to_principal text NOT NULL,
  relation text NOT NULL CHECK (relation IN (
    'colleague', 'manager', 'report', 'client', 'vendor',
    'friend', 'family', 'official', 'other'
  )),
  strength real NOT NULL CHECK (strength >= 0 AND strength <= 1),
  register jsonb NOT NULL,
  evidence jsonb NOT NULL,
  evidence_count integer NOT NULL CHECK (evidence_count >= 0),
  status text NOT NULL CHECK (status IN ('proposed', 'active', 'superseded', 'retracted')),
  valid_from timestamptz NOT NULL DEFAULT now(),
  valid_to timestamptz,
  supersedes text REFERENCES lar.relationship_edges (id) DEFERRABLE INITIALLY DEFERRED,
  superseded_by text REFERENCES lar.relationship_edges (id) DEFERRABLE INITIALLY DEFERRED,
  UNIQUE (lineage_id, version)
);

CREATE UNIQUE INDEX one_active_edge_per_lineage
  ON lar.relationship_edges (lineage_id)
  WHERE status = 'active';

CREATE FUNCTION lar.edge_forbid_content_update() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF NEW.id IS DISTINCT FROM OLD.id
     OR NEW.ns IS DISTINCT FROM OLD.ns
     OR NEW.lineage_id IS DISTINCT FROM OLD.lineage_id
     OR NEW.version IS DISTINCT FROM OLD.version
     OR NEW.from_principal IS DISTINCT FROM OLD.from_principal
     OR NEW.to_principal IS DISTINCT FROM OLD.to_principal
     OR NEW.relation IS DISTINCT FROM OLD.relation
     OR NEW.strength IS DISTINCT FROM OLD.strength
     OR NEW.register IS DISTINCT FROM OLD.register
     OR NEW.evidence IS DISTINCT FROM OLD.evidence
     OR NEW.evidence_count IS DISTINCT FROM OLD.evidence_count
     OR NEW.supersedes IS DISTINCT FROM OLD.supersedes
     OR NEW.valid_from IS DISTINCT FROM OLD.valid_from
  THEN
    RAISE EXCEPTION 'edge_append_only';
  END IF;

  IF NEW.status IS DISTINCT FROM OLD.status
     AND NEW.status NOT IN ('superseded', 'retracted')
  THEN
    RAISE EXCEPTION 'edge_append_only';
  END IF;

  IF NEW.status IS DISTINCT FROM OLD.status
     AND current_setting('lar.edge_confirm', true) IS DISTINCT FROM 'confirmed'
  THEN
    RAISE EXCEPTION 'edge_needs_confirm';
  END IF;
  RETURN NEW;
END;
$$;

CREATE TRIGGER edge_append_only
  BEFORE UPDATE ON lar.relationship_edges
  FOR EACH ROW
  EXECUTE FUNCTION lar.edge_forbid_content_update();

CREATE FUNCTION lar.edge_active_needs_confirm() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF NEW.status = 'active'
     AND current_setting('lar.edge_confirm', true) IS DISTINCT FROM 'confirmed'
  THEN
    RAISE EXCEPTION 'edge_needs_confirm';
  END IF;
  RETURN NEW;
END;
$$;

CREATE TRIGGER edge_active_needs_confirm
  BEFORE INSERT ON lar.relationship_edges
  FOR EACH ROW
  EXECUTE FUNCTION lar.edge_active_needs_confirm();

ALTER TABLE lar.relationship_edges ENABLE ROW LEVEL SECURITY;
CREATE POLICY ns_isolation ON lar.relationship_edges
  USING (lar.ns_visible(ns))
  WITH CHECK (ns = current_setting('lar.ns', true));

ALTER TABLE lar.identities OWNER TO lar_migrate;
ALTER TABLE lar.relationship_edges OWNER TO lar_migrate;
ALTER FUNCTION lar.identity_link_guard() OWNER TO lar_migrate;
ALTER FUNCTION lar.edge_forbid_content_update() OWNER TO lar_migrate;
ALTER FUNCTION lar.edge_active_needs_confirm() OWNER TO lar_migrate;

REVOKE ALL ON lar.identities FROM PUBLIC;
REVOKE ALL ON lar.relationship_edges FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.identity_link_guard() FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.edge_forbid_content_update() FROM PUBLIC;
REVOKE ALL ON FUNCTION lar.edge_active_needs_confirm() FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON lar.identities TO lar_app, lar_worker;
GRANT SELECT ON lar.identities TO lar_backup;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.relationship_edges TO lar_app, lar_worker;
GRANT SELECT ON lar.relationship_edges TO lar_backup;
GRANT EXECUTE ON FUNCTION lar.identity_link_guard() TO lar_app, lar_worker;
GRANT EXECUTE ON FUNCTION lar.edge_forbid_content_update() TO lar_app, lar_worker;
GRANT EXECUTE ON FUNCTION lar.edge_active_needs_confirm() TO lar_app, lar_worker;
