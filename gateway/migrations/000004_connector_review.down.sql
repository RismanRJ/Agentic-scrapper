DROP INDEX IF EXISTS idx_connectors_status_submitted;
ALTER TABLE connectors DROP COLUMN IF EXISTS submitted_at;
ALTER TABLE connectors DROP COLUMN IF EXISTS rejection_reason;
