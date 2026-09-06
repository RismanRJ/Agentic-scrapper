DROP INDEX IF EXISTS idx_connectors_due;

ALTER TABLE connectors ADD COLUMN run_every_days integer NOT NULL DEFAULT 0;
UPDATE connectors SET run_every_days = GREATEST(run_every_minutes / 1440, 0);
ALTER TABLE connectors
    DROP CONSTRAINT IF EXISTS connectors_run_every_minutes_check,
    DROP COLUMN run_every_minutes,
    ADD CONSTRAINT connectors_run_every_days_check
        CHECK (run_every_days BETWEEN 0 AND 365);

CREATE INDEX idx_connectors_due
    ON connectors (run_every_days, last_run_at)
    WHERE status = 'approved' AND run_every_days > 0;

DROP INDEX IF EXISTS idx_users_plan;
ALTER TABLE users DROP COLUMN IF EXISTS plan_code;
DROP TABLE IF EXISTS plans;
