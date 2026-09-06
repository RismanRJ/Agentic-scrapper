ALTER TABLE users
    DROP COLUMN IF EXISTS digest_enabled,
    DROP COLUMN IF EXISTS digest_last_sent_at;

ALTER TABLE connectors
    DROP CONSTRAINT IF EXISTS connectors_health_check,
    DROP COLUMN IF EXISTS last_item_count,
    DROP COLUMN IF EXISTS health_checked_at,
    DROP COLUMN IF EXISTS health_detail,
    DROP COLUMN IF EXISTS health;

DROP TABLE IF EXISTS changes;
DROP TABLE IF EXISTS observations;
