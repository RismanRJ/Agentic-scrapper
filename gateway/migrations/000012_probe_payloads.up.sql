-- The JSON a page fetched for itself, kept with the connector it produced.
--
-- The editor needs it to answer "also capture the category" on a page whose
-- markup never shows one: the listing API does, and without this the honest
-- answer is "the platform cannot infer categories" — true of the DOM, false
-- of the page.
--
-- Field names and shape are what matter, so this is capped at a sample.
ALTER TABLE connectors ADD COLUMN api_sample jsonb;

ALTER TABLE connector_probes ADD COLUMN api_sample jsonb;
