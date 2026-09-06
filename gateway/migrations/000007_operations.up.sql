-- Operational settings, scheduling, retention and notifications.
--
-- These live on the connector but are deliberately NOT part of the config an
-- admin approves. Approval is about what a connector reaches and extracts —
-- selectors, domains, actions, page budget. How often the owner runs it, how
-- long their own data is kept and whether they want a notification change
-- none of that, so requiring a re-review for them would make the review
-- meaningless through sheer volume.
ALTER TABLE connectors
    -- 0 means manual only. The orchestrator enqueues a run when this many
    -- days have passed since last_run_at.
    ADD COLUMN run_every_days   integer NOT NULL DEFAULT 0,
    -- Hard ceiling of 7 days, enforced here as well as in the API: this is
    -- the promise made about how long scraped third-party content is held.
    ADD COLUMN retention_days   integer NOT NULL DEFAULT 7,
    ADD COLUMN notify_on_finish boolean NOT NULL DEFAULT false,
    ADD COLUMN last_run_at      timestamptz,
    ADD CONSTRAINT connectors_run_every_days_check
        CHECK (run_every_days BETWEEN 0 AND 365),
    ADD CONSTRAINT connectors_retention_days_check
        CHECK (retention_days BETWEEN 1 AND 7);

-- Scheduling scans for "approved, due, not already running".
CREATE INDEX idx_connectors_due
    ON connectors (run_every_days, last_run_at)
    WHERE status = 'approved' AND run_every_days > 0;

-- Retention sweeps by age, per owner.
CREATE INDEX idx_items_scraped_at ON items (scraped_at);

CREATE TABLE notifications (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind       text NOT NULL,
    title      text NOT NULL,
    body       text NOT NULL DEFAULT '',
    -- Kept when the job is deleted rather than cascading: "your run finished"
    -- is still true and still worth reading after retention removed the run.
    job_id     uuid REFERENCES jobs(id) ON DELETE SET NULL,
    read_at    timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_notifications_unread
    ON notifications (user_id, created_at DESC)
    WHERE read_at IS NULL;
