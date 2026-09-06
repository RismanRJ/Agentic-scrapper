-- Scratch space for the connector editor's scoping pass.
--
-- Columns on connectors rather than a table of their own: a connector has
-- at most one scoping request in flight, the result is meaningless once the
-- config it was derived against changes, and both of those are exactly what
-- "a column on the row" means.
ALTER TABLE connectors
    ADD COLUMN scope_status  text,
    ADD COLUMN scope_request text,
    ADD COLUMN scope_result  jsonb,
    ADD COLUMN scope_error   text,
    ADD CONSTRAINT connectors_scope_status_check
        CHECK (scope_status IS NULL
               OR scope_status IN ('running', 'ready', 'failed'));
