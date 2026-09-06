-- Billing plans, and the schedule granularity they gate.
--
-- Plans are the catalogue of limits; `quotas` stays the per-user row the
-- job path already reads. Assigning a plan copies its limits into that row,
-- which means nothing downstream had to learn about plans, and an admin can
-- still override one account's limits without inventing a plan for it.

CREATE TABLE plans (
    code                 text PRIMARY KEY,
    name                 text NOT NULL,
    -- Minor units (paise/cents), so no float ever touches money.
    price_cents          integer NOT NULL DEFAULT 0,
    currency             text NOT NULL DEFAULT 'INR',
    -- The feature being sold: how often a connector may run itself.
    min_interval_minutes integer NOT NULL,
    max_concurrent_jobs  integer NOT NULL,
    jobs_per_hour        integer NOT NULL,
    storage_bytes_cap    bigint  NOT NULL,
    sort_order           integer NOT NULL DEFAULT 0,
    CONSTRAINT plans_min_interval_check CHECK (min_interval_minutes >= 5)
);

INSERT INTO plans
    (code, name, price_cents, currency, min_interval_minutes,
     max_concurrent_jobs, jobs_per_hour, storage_bytes_cap, sort_order)
VALUES
    ('free',    'Free',    0,    'INR', 1440, 1,  5,  1073741824,  1),
    ('daily',   'Daily',   49900,'INR', 720,  3,  20, 5368709120,  2),
    ('hourly',  'Hourly',  199900,'INR', 60,  5,  60, 26843545600, 3),
    ('realtime','Realtime',499900,'INR', 15,  10, 240, 107374182400, 4);

ALTER TABLE users
    ADD COLUMN plan_code text NOT NULL DEFAULT 'free' REFERENCES plans(code);

CREATE INDEX idx_users_plan ON users (plan_code);

-- Existing accounts predate plans and were running on the old default
-- quota, which is closest to 'daily'. Downgrading them silently would take
-- away capacity they already had.
UPDATE users SET plan_code = 'daily';

-- Schedule granularity moves from days to minutes, because that is the
-- thing being sold. Backfilled rather than reset: a connector already set
-- to run every 2 days keeps running every 2 days.
ALTER TABLE connectors ADD COLUMN run_every_minutes integer NOT NULL DEFAULT 0;
UPDATE connectors SET run_every_minutes = run_every_days * 1440;

ALTER TABLE connectors
    DROP CONSTRAINT IF EXISTS connectors_run_every_days_check,
    DROP COLUMN run_every_days,
    -- 0 is manual. Anything else is floored at the tightest plan's limit;
    -- which plans may actually reach it is checked per-user at write time.
    ADD CONSTRAINT connectors_run_every_minutes_check
        CHECK (run_every_minutes = 0 OR run_every_minutes BETWEEN 5 AND 525600);

DROP INDEX IF EXISTS idx_connectors_due;
CREATE INDEX idx_connectors_due
    ON connectors (run_every_minutes, last_run_at)
    WHERE status = 'approved' AND run_every_minutes > 0;
