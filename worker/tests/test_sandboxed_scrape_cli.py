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
    monkeypatch.setattr(
        cli.assets, "download_all",
        lambda urls, **k: {u: cli.assets.Downloaded(b"fake", "image/png", "requests") for u in urls},
    )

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
    monkeypatch.setattr(cli.assets, "download_all", lambda urls, **k: {})

    code = cli.main()
    out = json.loads(capsys.readouterr().out)
    assert code == 0
    # An image is one optional facet of a record — losing it must not lose
    # the record, whose fields are the actual payload.
    assert len(out["items"]) == 1
    assert out["items"][0]["fields"]["title"] == "Broken"
    assert out["items"][0]["image_b64"] is None
    assert any("image could not be fetched" in d for d in out["diagnostics"])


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
