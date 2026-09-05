-- Generalize the item model: scraped records are no longer required to be
-- images.
--
-- The product is a niche-driven scraper whose output feeds a moodboard AND
-- downstream use, so an article, a price point or a review has to be a
-- first-class record. Previously `images` had image_url/storage_path NOT
-- NULL, which made imageless records impossible to store at all.
--
-- `images` + `image_metadata` collapse into one `items` table carrying a
-- JSONB bag of connector-declared fields. A bag rather than typed columns
-- because there is no dominant data shape — each connector's `selectors`
-- decide what a record contains.

CREATE TABLE items (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    connector_id uuid NOT NULL REFERENCES connectors(id) ON DELETE CASCADE,
    job_id       uuid NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    owner_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,

    source_url   text,
    -- whatever the connector's selectors named: title, price, author, ...
    fields       jsonb NOT NULL DEFAULT '{}',

    -- image is now one optional facet of a record, not its reason to exist
    image_url    text,
    storage_path text,
    size_bytes   bigint NOT NULL DEFAULT 0,
    quality_tier text NOT NULL DEFAULT 'preview'
                 CHECK (quality_tier IN ('preview', 'full')),
    phash        text,
    palette      jsonb,

    -- dedupe key for records with no image to perceptually hash
    content_hash text,

    moderation_verdict text NOT NULL DEFAULT 'pending'
                       CHECK (moderation_verdict IN ('pending', 'clean', 'flagged')),
    raw_json_ref text,
    scraped_at   timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_items_owner ON items(owner_id);
CREATE INDEX idx_items_connector ON items(connector_id);
CREATE INDEX idx_items_job ON items(job_id);
CREATE INDEX idx_items_phash ON items(phash);
CREATE INDEX idx_items_content_hash ON items(content_hash);
-- fields is queried by key for niche filtering (price ranges, tags, ...)
CREATE INDEX idx_items_fields ON items USING gin (fields);

-- Carry over anything already scraped, folding the old typed metadata
-- columns into the JSONB bag.
INSERT INTO items (
    id, connector_id, job_id, owner_id, image_url, storage_path, size_bytes,
    quality_tier, phash, palette, moderation_verdict, scraped_at, fields, raw_json_ref
)
SELECT
    i.id, i.connector_id, i.job_id, i.owner_id, i.image_url, i.storage_path,
    i.size_bytes, i.quality_tier, i.phash, i.palette, i.moderation_verdict, i.scraped_at,
    COALESCE(
        jsonb_strip_nulls(jsonb_build_object(
            'title', m.title,
            'description', m.description,
            'price', m.price,
            'currency', m.currency,
            'tags', to_jsonb(m.tags)
        )),
        '{}'::jsonb
    ),
    m.raw_json_ref
FROM images i
LEFT JOIN image_metadata m ON m.image_id = i.id;

-- Repoint dependents, then drop the image-only tables.
ALTER TABLE image_embeddings RENAME TO item_embeddings;
ALTER TABLE item_embeddings RENAME COLUMN image_id TO item_id;
ALTER TABLE item_embeddings DROP CONSTRAINT image_embeddings_image_id_fkey;
ALTER TABLE item_embeddings ADD CONSTRAINT item_embeddings_item_id_fkey
    FOREIGN KEY (item_id) REFERENCES items(id) ON DELETE CASCADE;

ALTER TABLE board_items RENAME COLUMN image_id TO item_id;
ALTER TABLE board_items DROP CONSTRAINT board_items_image_id_fkey;
ALTER TABLE board_items ADD CONSTRAINT board_items_item_id_fkey
    FOREIGN KEY (item_id) REFERENCES items(id) ON DELETE CASCADE;

DROP TABLE image_metadata;
DROP TABLE images;
