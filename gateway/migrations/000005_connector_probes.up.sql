-- Connector builder (§2a): user gives a URL + a plain-language description,
-- the platform probes the page and proposes a skill.md. The raw YAML stays
-- an internal representation — users confirm a preview, not markup.
--
-- This table doubles as the transient egress grant that Phases 3 and 8 both
-- deferred. Probing means fetching a domain nobody has approved yet, so the
-- allowlist includes domains from *recent* probes alongside approved
-- connectors. A separate grants table would carry the same rows with an
-- extra join — the probe IS the grant, and it expires on its own.
CREATE TABLE connector_probes (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    url         text NOT NULL,
    domain      text NOT NULL,
    description text NOT NULL,

    status      text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
    -- what the LLM proposed, for the user to confirm
    proposed_skill_md text,
    -- a handful of records extracted with that proposal, so the preview
    -- shows real data rather than asking anyone to trust a selector
    sample_items jsonb NOT NULL DEFAULT '[]',
    error        text,

    created_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);

CREATE INDEX idx_connector_probes_owner ON connector_probes(owner_id);
-- The allowlist sync reads recent probes by created_at on every tick.
CREATE INDEX idx_connector_probes_created ON connector_probes(created_at);
