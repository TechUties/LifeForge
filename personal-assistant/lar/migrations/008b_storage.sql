-- S8.2 system table. storage_datasets is on the system-table list and has no ns column.
-- Do not add one. Rows are dataset ids, sizes and enums, not personal content.

CREATE TABLE lar.storage_datasets (
  dataset_id text PRIMARY KEY,
  kind text NOT NULL,
  location text NOT NULL,
  volume text NOT NULL,
  bytes bigint NOT NULL CHECK (bytes >= 0),
  last_access timestamptz,
  last_modified timestamptz,
  active_refs integer NOT NULL DEFAULT 0 CHECK (active_refs >= 0),
  recoverability real NOT NULL CHECK (recoverability >= 0 AND recoverability <= 1),
  recover_how text NOT NULL DEFAULT '',
  owner_pin boolean NOT NULL DEFAULT false,
  sole_copy boolean NOT NULL DEFAULT false,
  sensitivity text NOT NULL CHECK (sensitivity IN ('public', 'personal', 'sensitive', 'secret')),
  scanned_at timestamptz NOT NULL DEFAULT now(),
  open_file boolean NOT NULL DEFAULT false,
  family text
);

CREATE INDEX storage_datasets_kind ON lar.storage_datasets (kind);
CREATE INDEX storage_datasets_volume ON lar.storage_datasets (volume);

ALTER TABLE lar.storage_datasets OWNER TO lar_migrate;

REVOKE ALL ON lar.storage_datasets FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON lar.storage_datasets TO lar_app, lar_worker;
GRANT SELECT ON lar.storage_datasets TO lar_backup;
