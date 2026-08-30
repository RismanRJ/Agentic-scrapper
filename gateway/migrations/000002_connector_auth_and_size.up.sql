-- Connector auth credentials (§6 bullet 5): encrypted at rest (AES-GCM, see
-- internal/cryptobox), scoped per (owner_id, connector_id), never written
-- into connectors.parsed_config or a shared/curated connector copy. No
-- API writes to this yet — cookie/api_key auth types are already validated
-- in the Pydantic schema but not wired to anything. The table + crypto
-- primitive are built now per this phase; wiring is deferred until a
-- connector actually needs stored auth.
CREATE TABLE connector_credentials (
    connector_id uuid PRIMARY KEY REFERENCES connectors(id) ON DELETE CASCADE,
    owner_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ciphertext   bytea NOT NULL,
    nonce        bytea NOT NULL,
    updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_connector_credentials_owner ON connector_credentials(owner_id);

-- Needed to enforce quotas.storage_bytes_cap (§6 bullet 4) without a
-- separate per-object HEAD request to MinIO for every quota check.
ALTER TABLE images ADD COLUMN size_bytes bigint NOT NULL DEFAULT 0;
