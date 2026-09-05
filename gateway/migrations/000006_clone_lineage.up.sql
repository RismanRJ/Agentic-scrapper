-- A clone of an approved connector is usable immediately (§6b).
--
-- Re-reviewing it was wrong: risk tier describes the target site and what
-- the connector does (§6a — green=static, yellow=JS, red=evasion), not who
-- owns the copy. An unmodified clone of an approved config, on a domain
-- already in the allowlist, has nothing left to assess.
--
-- cloned_from records that lineage, so an edit can send the copy back to
-- review while an untouched clone stays approved.
ALTER TABLE connectors ADD COLUMN cloned_from uuid REFERENCES connectors(id) ON DELETE SET NULL;
CREATE INDEX idx_connectors_cloned_from ON connectors(cloned_from);
