-- Go owns all schema migrations (golang-migrate). Python never runs DDL —
-- see gateway/migrations/README.md.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email         text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    role          text NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE connectors (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name          text NOT NULL,
    domain        text NOT NULL,
    raw_skill_md  text NOT NULL,
    parsed_config jsonb NOT NULL,
    -- set only at admin approval (Phase 8) — null until then, see §6a
    risk_tier     text CHECK (risk_tier IN ('green', 'yellow', 'red')),
    status        text NOT NULL DEFAULT 'draft'
                  CHECK (status IN ('draft', 'pending', 'approved', 'rejected')),
    approved_by   uuid REFERENCES users(id),
    approved_at   timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_connectors_owner ON connectors(owner_id);
CREATE INDEX idx_connectors_status ON connectors(status);

-- Selector cache (§3) and JSON field-mapping cache (§7). Kept separate from
-- connectors.parsed_config so the approved config stays immutable while these
-- learned values evolve run over run.
CREATE TABLE connector_cache (
    connector_id       uuid PRIMARY KEY REFERENCES connectors(id) ON DELETE CASCADE,
    selector_overrides jsonb NOT NULL DEFAULT '{}',
    json_field_mapping jsonb NOT NULL DEFAULT '{}',
    updated_at         timestamptz NOT NULL DEFAULT now()
);

-- Postgres is the job-state source of truth, not Celery's result backend.
CREATE TABLE jobs (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    connector_id uuid NOT NULL REFERENCES connectors(id) ON DELETE CASCADE,
    owner_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    state        text NOT NULL DEFAULT 'queued'
                 CHECK (state IN ('queued', 'running', 'succeeded', 'failed')),
    tier_reached smallint,
    error        text,
    enqueued_at  timestamptz NOT NULL DEFAULT now(),
    started_at   timestamptz,
    finished_at  timestamptz,
    stats        jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX idx_jobs_owner ON jobs(owner_id);
CREATE INDEX idx_jobs_connector ON jobs(connector_id);
CREATE INDEX idx_jobs_state ON jobs(state);

CREATE TABLE images (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    connector_id       uuid NOT NULL REFERENCES connectors(id) ON DELETE CASCADE,
    job_id             uuid NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    owner_id           uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    image_url          text NOT NULL,
    storage_path       text NOT NULL,
    quality_tier       text NOT NULL DEFAULT 'preview'
                       CHECK (quality_tier IN ('preview', 'full')),
    phash              text,
    palette            jsonb,
    moderation_verdict text NOT NULL DEFAULT 'pending'
                       CHECK (moderation_verdict IN ('pending', 'clean', 'flagged')),
    scraped_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_images_owner ON images(owner_id);
CREATE INDEX idx_images_connector ON images(connector_id);
CREATE INDEX idx_images_job ON images(job_id);
CREATE INDEX idx_images_phash ON images(phash);

CREATE TABLE image_metadata (
    image_id       uuid PRIMARY KEY REFERENCES images(id) ON DELETE CASCADE,
    title          text,
    price          numeric(12, 2),
    currency       text,
    description    text,
    tags           text[] NOT NULL DEFAULT '{}',
    source_item_id text,
    -- pointer into MinIO for the raw captured JSON payload (§7) so mappings
    -- can be recomputed without re-scraping
    raw_json_ref   text
);

-- 512 dims = CLIP ViT-B/32 output (open_clip). If the embed stage later
-- switches models, this column width moves with it.
CREATE TABLE image_embeddings (
    image_id  uuid PRIMARY KEY REFERENCES images(id) ON DELETE CASCADE,
    embedding vector(512) NOT NULL
);
CREATE INDEX idx_image_embeddings_hnsw ON image_embeddings
    USING hnsw (embedding vector_cosine_ops);

CREATE TABLE boards (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id   uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_boards_owner ON boards(owner_id);

-- Fabric.js transform per item on a board.
CREATE TABLE board_items (
    id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    board_id uuid NOT NULL REFERENCES boards(id) ON DELETE CASCADE,
    image_id uuid NOT NULL REFERENCES images(id) ON DELETE CASCADE,
    x        double precision NOT NULL DEFAULT 0,
    y        double precision NOT NULL DEFAULT 0,
    scale    double precision NOT NULL DEFAULT 1,
    rotation double precision NOT NULL DEFAULT 0,
    z_index  integer NOT NULL DEFAULT 0,
    UNIQUE (board_id, image_id)
);
CREATE INDEX idx_board_items_board ON board_items(board_id);

CREATE TABLE quotas (
    user_id             uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    max_concurrent_jobs integer NOT NULL DEFAULT 3,
    jobs_per_hour       integer NOT NULL DEFAULT 20,
    storage_bytes_cap   bigint NOT NULL DEFAULT 5368709120 -- 5 GiB
);
