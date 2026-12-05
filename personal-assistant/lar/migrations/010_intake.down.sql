DROP TABLE IF EXISTS lar.claims;
DROP TABLE IF EXISTS lar.intake;

DO $$
DECLARE
  cons text;
BEGIN
  SELECT c.conname INTO cons
  FROM pg_constraint c
  JOIN pg_class t ON c.conrelid = t.oid
  JOIN pg_namespace n ON t.relnamespace = n.oid
  WHERE n.nspname = 'lar'
    AND t.relname = 'memory_records'
    AND c.contype = 'c'
    AND pg_get_constraintdef(c.oid) ILIKE '%supersession_reason%';
  IF cons IS NOT NULL THEN
    EXECUTE format('ALTER TABLE lar.memory_records DROP CONSTRAINT %I', cons);
  END IF;
END$$;

ALTER TABLE lar.memory_records ADD CONSTRAINT memory_records_supersession_reason_check
  CHECK (
    supersession_reason IS NULL
    OR supersession_reason IN ('corrected', 'changed_in_world', 'merged', 'expired')
  );
