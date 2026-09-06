import json

import sandboxed_scrape_cli as cli

SKILL_MD = """---
name: test_connector
base_url: "https://example.com/items"
auth: none
rate_limit: "1 req / 2s"
pagination:
  type: none
  max_pages: 1
selectors:
  item: ".card"
  image: "img"
  title: ".title"
output_schema: [image_url, title]
allowed_actions: [read, extract]
---
"""


def test_missing_spec_env_var(monkeypatch, capsys):
    monkeypatch.delenv("JOB_SPEC_JSON", raising=False)
    code = cli.main()
    assert code == 1
    assert "JOB_SPEC_JSON" in json.loads(capsys.readouterr().out)["error"]


def test_unsupported_tier(monkeypatch, capsys):
    monkeypatch.setenv("JOB_SPEC_JSON", json.dumps({"raw_skill_md": SKILL_MD, "tier": 2}))
    code = cli.main()
    assert code == 1
    assert "tier" in json.loads(capsys.readouterr().out)["error"]


def test_happy_path_downloads_and_encodes_images(monkeypatch, capsys):
    from scrapers.ladder import ScrapedItem

    monkeypatch.setenv("JOB_SPEC_JSON", json.dumps({"raw_skill_md": SKILL_MD, "tier": 1}))
    monkeypatch.setattr(
        cli, "tier1_fetch",
        lambda config, body: [ScrapedItem(image_url="https://example.com/a.png", fields={"title": "A"})],
    )
    monkeypatch.setattr(cli, "_download", lambda url: ("ZmFrZQ==", "image/png", 5))

    code = cli.main()
    out = json.loads(capsys.readouterr().out)
    assert code == 0
    assert out["tier_reached"] == 1
    assert len(out["items"]) == 1
    assert out["items"][0]["image_b64"] == "ZmFrZQ=="
    assert out["items"][0]["content_type"] == "image/png"


def test_record_survives_a_failed_image_download(monkeypatch, capsys):
    from scrapers.ladder import ScrapedItem

    monkeypatch.setenv("JOB_SPEC_JSON", json.dumps({"raw_skill_md": SKILL_MD, "tier": 1}))
    monkeypatch.setattr(
        cli, "tier1_fetch",
        lambda config, body: [ScrapedItem(image_url="https://example.com/broken.png", fields={"title": "Broken"})],
    )
    monkeypatch.setattr(cli, "_download", lambda url: (None, "", 0))

    code = cli.main()
    out = json.loads(capsys.readouterr().out)
    assert code == 0
    # An image is one optional facet of a record — losing it must not lose
    # the record, whose fields are the actual payload.
    assert len(out["items"]) == 1
    assert out["items"][0]["fields"]["title"] == "Broken"
    assert out["items"][0]["image_b64"] is None
    assert any("image download failed" in d for d in out["diagnostics"])


class _FakeStreamResponse:
    """Mimics requests.Response used as a context manager with stream=True —
    just enough surface for _download()'s streaming/cap logic."""

    def __init__(self, chunks: list[bytes], content_length: str | None = None):
        self._chunks = chunks
        self.headers = {"content-type": "image/png"}
        if content_length is not None:
            self.headers["content-length"] = content_length

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        yield from self._chunks


def test_download_rejects_by_content_length_header_without_reading_body(monkeypatch):
    # A body that would blow the cap if ever iterated — content-length alone
    # must be enough to reject before any chunk is read.
    def boom():
        raise AssertionError("must not iterate chunks when content-length already exceeds the cap")

    fake = _FakeStreamResponse(chunks=[], content_length=str(cli.MAX_ITEM_BYTES + 1))
    fake.iter_content = lambda chunk_size: boom()  # type: ignore[method-assign]
    monkeypatch.setattr(cli.requests, "get", lambda *a, **k: fake)

    image_b64, content_type, size = cli._download("https://example.com/huge.png")
    assert image_b64 is None
    assert size == 0


def test_download_aborts_mid_stream_when_no_content_length_but_actual_size_exceeds_cap(monkeypatch):
    big_chunk = b"x" * (cli.MAX_ITEM_BYTES + 1)
    fake = _FakeStreamResponse(chunks=[big_chunk], content_length=None)
    monkeypatch.setattr(cli.requests, "get", lambda *a, **k: fake)

    image_b64, content_type, size = cli._download("https://example.com/huge-unknown-size.png")
    assert image_b64 is None
    assert size == 0


def test_download_succeeds_for_content_under_the_cap(monkeypatch):
    fake = _FakeStreamResponse(chunks=[b"small content"], content_length=None)
    monkeypatch.setattr(cli.requests, "get", lambda *a, **k: fake)

    image_b64, content_type, size = cli._download("https://example.com/small.png")
    assert image_b64 is not None
    assert content_type == "image/png"
    assert size == len(b"small content")


def test_network_capture_failure_does_not_lose_the_scrape(monkeypatch, capsys):
    """§7 capture is enrichment. It only runs on obscura, so on a site
    obscura cannot render it raises — and it raises *after* the records are
    already in hand. Losing them to it costs a whole job for a nice-to-have.
    """
    import sandboxed_scrape_cli as cli
    from scrapers.ladder import ScrapedItem, ScrapeResult

    monkeypatch.setenv("JOB_SPEC_JSON", json.dumps({
        "tier": 1,
        "raw_skill_md": SKILL_MD,
    }))
    monkeypatch.setattr(cli, "run_ladder", lambda *a, **k: ScrapeResult(
        items=[ScrapedItem(fields={"title": "Widget"}, image_url=None, source_url="https://example.com/1")],
        tier_reached=2,
        diagnostics=[],
    ))

    def exploding_capture(*a, **k):
        raise RuntimeError("obscura fetch failed for https://example.com/")

    monkeypatch.setattr(cli.tier2_obscura, "capture_network_json", exploding_capture)

    assert cli.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["items"]) == 1, "the scraped record was thrown away"
    assert out["network_json"] == []
    assert any("network JSON capture skipped" in d for d in out["diagnostics"])
