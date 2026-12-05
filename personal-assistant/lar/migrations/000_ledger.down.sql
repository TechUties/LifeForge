DROP TABLE IF EXISTS lar.schema_migrations;
DROP SCHEMA IF EXISTS lar CASCADE;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lar_migrate') THEN
    DROP ROLE lar_migrate;
  END IF;
END$$;