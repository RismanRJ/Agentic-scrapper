-- Retention becomes something a plan sells, and moodboards expire too.
--
-- Retention was a flat 7-day ceiling for everyone. Making it per-plan means
-- the number has to live with the other plan limits rather than as a
-- constant in three languages — the ceiling is now whatever the account's
-- plan says, and raising what a paid tier offers is a row, not a deploy.
ALTER TABLE plans
    ADD COLUMN max_retention_days integer NOT NULL DEFAULT 7,
    ADD CONSTRAINT plans_max_retention_check
        CHECK (max_retention_days BETWEEN 1 AND 365);

UPDATE plans SET max_retention_days = 3 WHERE code = 'free';
UPDATE plans SET max_retention_days = 5 WHERE code = 'daily';
UPDATE plans SET max_retention_days = 7 WHERE code = 'hourly';
UPDATE plans SET max_retention_days = 7 WHERE code = 'realtime';

-- The old CHECK hardcoded the 7-day ceiling. The real ceiling is now the
-- account's plan, checked at write time; this keeps a sane absolute bound
-- so a bad write can't ask for a decade.
ALTER TABLE connectors
    DROP CONSTRAINT IF EXISTS connectors_retention_days_check,
    ADD CONSTRAINT connectors_retention_days_check
        CHECK (retention_days BETWEEN 1 AND 365);

-- Accounts on Free had connectors set to the old 7-day default, which is
-- more than the plan now allows. Bring them down rather than leaving rows
-- that quietly exceed the tier they are on.
UPDATE connectors c
SET retention_days = p.max_retention_days
FROM users u
JOIN plans p ON p.code = u.plan_code
WHERE u.id = c.owner_id AND c.retention_days > p.max_retention_days;

-- Boards expire on the same clock as the content in them. Keyed off
-- updated_at, not created_at: a board someone is still arranging is in use,
-- and deleting it out from under them because it was made a week ago would
-- be the wrong reading of "retention".
CREATE INDEX idx_boards_updated_at ON boards (updated_at);
