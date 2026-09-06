-- Observations: what was true about a product, each time we looked.
--
-- The system used to throw this away. Dedupe compared a re-scrape against
-- what was already stored and skipped anything it had seen, so a run that
-- found the same catalogue at a new price recorded "0 records stored" —
-- discarding the one fact worth having. And retention then deleted what
-- was left after a few days.
--
-- So the split that makes this a product: images are copyright-risky and
-- expensive and keep expiring on the plan's clock, while prices, titles and
-- availability are facts about a public listing, cheap to keep and safe to
-- accumulate. Facts live here, append-only, and outlive the images they
-- came with.
CREATE TABLE observations (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    connector_id uuid NOT NULL REFERENCES connectors(id) ON DELETE CASCADE,
    owner_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    job_id       uuid REFERENCES jobs(id) ON DELETE SET NULL,

    -- Stable identity for "the same product across runs", derived from the
    -- most durable thing the page gave us (see worker/pipeline/identity.py).
    -- Not a foreign key to items: items expire, this must not.
    product_key  text NOT NULL,
    title        text,
    -- Numeric so it can be compared and averaged. The raw string is kept
    -- alongside it because currency and formatting are part of the fact,
    -- and because a parse that goes wrong should be auditable.
    price        numeric(12, 2),
    price_raw    text,
    currency     text,
    in_stock     boolean,
    -- Position in the listing. A product climbing the grid is a signal in
    -- its own right — merchandisers move what sells to the top.
    rank         integer,
    source_url   text,
    fields       jsonb NOT NULL DEFAULT '{}'::jsonb,
    observed_at  timestamptz NOT NULL DEFAULT now()
);

-- The query this table exists for: one product's history, newest first.
CREATE INDEX idx_observations_product
    ON observations (connector_id, product_key, observed_at DESC);
-- And the digest: everything an account saw in a window.
CREATE INDEX idx_observations_owner_time ON observations (owner_id, observed_at DESC);

-- Changes are computed once, when a run lands, rather than derived on every
-- read. A price drop is a fact about a moment; recomputing it later from a
-- shifting window would let the same event appear and disappear depending
-- on when someone looked.
CREATE TABLE changes (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    connector_id uuid NOT NULL REFERENCES connectors(id) ON DELETE CASCADE,
    owner_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    job_id       uuid REFERENCES jobs(id) ON DELETE SET NULL,
    product_key  text NOT NULL,
    kind         text NOT NULL,
    title        text,
    old_price    numeric(12, 2),
    new_price    numeric(12, 2),
    currency     text,
    detected_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT changes_kind_check CHECK (kind IN
        ('new', 'price_drop', 'price_rise', 'back_in_stock', 'gone'))
);

CREATE INDEX idx_changes_owner_time ON changes (owner_id, detected_at DESC);
CREATE INDEX idx_changes_connector_time ON changes (connector_id, detected_at DESC);

-- Connector health.
--
-- A site reshuffles its markup, the selectors match nothing, the job still
-- reports success, and the customer finds out when their board is empty.
-- That is the single most common reason people abandon a scraping product,
-- so a run that collapses relative to this connector's own history is
-- recorded as a state, not left as an absence.
ALTER TABLE connectors
    ADD COLUMN health           text NOT NULL DEFAULT 'unknown',
    ADD COLUMN health_detail    text,
    ADD COLUMN health_checked_at timestamptz,
    ADD COLUMN last_item_count  integer,
    ADD CONSTRAINT connectors_health_check
        CHECK (health IN ('unknown', 'ok', 'degraded', 'broken'));

-- Digest scheduling. Kept per user so a send failure retries rather than
-- skipping a week silently.
ALTER TABLE users
    ADD COLUMN digest_last_sent_at timestamptz,
    ADD COLUMN digest_enabled      boolean NOT NULL DEFAULT true;
