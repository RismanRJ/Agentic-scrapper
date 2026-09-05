-- Connector approval flow (§6b). status/risk_tier/approved_by/approved_at
-- already exist from 000001; what's missing is why something was rejected
-- and when it was submitted for review.

ALTER TABLE connectors ADD COLUMN rejection_reason text;
ALTER TABLE connectors ADD COLUMN submitted_at timestamptz;

-- The review queue is polled by status; approved domains are read on every
-- allowlist regeneration.
CREATE INDEX idx_connectors_status_submitted ON connectors(status, submitted_at);
