DROP INDEX IF EXISTS idx_boards_updated_at;

UPDATE connectors SET retention_days = LEAST(retention_days, 7);
ALTER TABLE connectors
    DROP CONSTRAINT IF EXISTS connectors_retention_days_check,
    ADD CONSTRAINT connectors_retention_days_check
        CHECK (retention_days BETWEEN 1 AND 7);

ALTER TABLE plans
    DROP CONSTRAINT IF EXISTS plans_max_retention_check,
    DROP COLUMN IF EXISTS max_retention_days;
