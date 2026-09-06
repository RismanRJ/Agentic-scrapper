-- What a run did, step by step, written as it happens.
--
-- Until now a run's only account of itself was a `diagnostics` array
-- written at the end, which meant a job in progress could say nothing at
-- all — and a job that died mid-flight said nothing ever. Both are the
-- moments someone most wants to know what happened.
CREATE TABLE job_events (
    id       bigserial PRIMARY KEY,
    job_id   uuid NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    at       timestamptz NOT NULL DEFAULT now(),
    -- 'info' is the narrative, 'warn' is something degraded but survivable,
    -- 'error' is why it stopped. Kept to three because a level nobody can
    -- act on differently is decoration.
    level    text NOT NULL DEFAULT 'info',
    message  text NOT NULL,
    CONSTRAINT job_events_level_check CHECK (level IN ('info', 'warn', 'error'))
);

-- Always read as "this job's events, in order".
CREATE INDEX idx_job_events_job ON job_events (job_id, id);
