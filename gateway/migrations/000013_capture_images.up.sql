-- Whether a connector downloads and stores images at all.
--
-- Operational rather than part of the reviewed config: turning it off only
-- ever narrows what a connector fetches, and turning it back on uses an
-- image selector the reviewer already approved. So it changes cost and
-- storage, never reach, and does not go back for re-approval.
--
-- Images are ~95% of the bytes a scrape moves and nearly all of the
-- storage it consumes, while prices and titles are what change detection
-- runs on. Price monitoring does not need pictures, and being made to pay
-- for them is the difference between watching five competitors and fifty.
ALTER TABLE connectors
    ADD COLUMN capture_images boolean NOT NULL DEFAULT true;
