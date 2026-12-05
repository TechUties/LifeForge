DROP FUNCTION IF EXISTS lar.act_scope_valid(text, text, text, text, timestamptz);
DROP FUNCTION IF EXISTS lar.ensure_partitions();
DROP TABLE IF EXISTS lar.origin_jti;
DROP TABLE IF EXISTS lar.event_dedupe;
DROP TABLE IF EXISTS lar.events CASCADE;
DROP FUNCTION IF EXISTS lar.ns_visible(text);

REVOKE ALL ON SCHEMA lar FROM lar_app, lar_worker, lar_relay, lar_backup;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_backup') THEN
    DROP ROLE lar_backup;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_relay') THEN
    DROP ROLE lar_relay;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_worker') THEN
    DROP ROLE lar_worker;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_app') THEN
    DROP ROLE lar_app;
  END IF;
END$$;
