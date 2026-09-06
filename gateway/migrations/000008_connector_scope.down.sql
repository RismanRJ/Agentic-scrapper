ALTER TABLE connectors
    DROP CONSTRAINT IF EXISTS connectors_scope_status_check,
    DROP COLUMN IF EXISTS scope_error,
    DROP COLUMN IF EXISTS scope_result,
    DROP COLUMN IF EXISTS scope_request,
    DROP COLUMN IF EXISTS scope_status;
