-- Reverse the generalization. Records with no image cannot exist in the old
-- schema, so they are dropped on the way down — the down path is for local
-- rollback, not a lossless round trip.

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
    scraped_at         timestamptz NOT NULL DEFAULT now(),
    size_bytes         bigint NOT NULL DEFAULT 0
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
    raw_json_ref   text
);

INSERT INTO images (id, connector_id, job_id, owner_id, image_url, storage_path,
                    quality_tier, phash, palette, moderation_verdict, scraped_at, size_bytes)
SELECT id, connector_id, job_id, owner_id, image_url, storage_path, quality_tier,
       phash, palette, moderation_verdict, scraped_at, size_bytes
FROM items
WHERE image_url IS NOT NULL AND storage_path IS NOT NULL;

INSERT INTO image_metadata (image_id, title, description, price, currency, tags, raw_json_ref)
SELECT i.id,
       i.fields ->> 'title',
       i.fields ->> 'description',
       (i.fields ->> 'price')::numeric,
       i.fields ->> 'currency',
       COALESCE(ARRAY(SELECT jsonb_array_elements_text(i.fields -> 'tags')), '{}'),
       i.raw_json_ref
FROM items i
WHERE i.image_url IS NOT NULL AND i.storage_path IS NOT NULL;

ALTER TABLE board_items DROP CONSTRAINT board_items_item_id_fkey;
ALTER TABLE board_items RENAME COLUMN item_id TO image_id;
ALTER TABLE board_items ADD CONSTRAINT board_items_image_id_fkey
    FOREIGN KEY (image_id) REFERENCES images(id) ON DELETE CASCADE;

ALTER TABLE item_embeddings DROP CONSTRAINT item_embeddings_item_id_fkey;
ALTER TABLE item_embeddings RENAME COLUMN item_id TO image_id;
ALTER TABLE item_embeddings RENAME TO image_embeddings;
ALTER TABLE image_embeddings ADD CONSTRAINT image_embeddings_image_id_fkey
    FOREIGN KEY (image_id) REFERENCES images(id) ON DELETE CASCADE;

DROP TABLE items;
