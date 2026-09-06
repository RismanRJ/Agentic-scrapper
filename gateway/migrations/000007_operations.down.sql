DROP TABLE IF EXISTS notifications;

DROP INDEX IF EXISTS idx_items_scraped_at;
DROP INDEX IF EXISTS idx_connectors_due;

ALTER TABLE connectors
    DROP CONSTRAINT IF EXISTS connectors_retention_days_check,
    DROP CONSTRAINT IF EXISTS connectors_run_every_days_check,
    DROP COLUMN IF EXISTS last_run_at,
    DROP COLUMN IF EXISTS notify_on_finish,
    DROP COLUMN IF EXISTS retention_days,
    DROP COLUMN IF EXISTS run_every_days;
