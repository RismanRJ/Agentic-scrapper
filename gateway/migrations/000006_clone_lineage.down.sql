DROP INDEX IF EXISTS idx_connectors_cloned_from;
ALTER TABLE connectors DROP COLUMN IF EXISTS cloned_from;
