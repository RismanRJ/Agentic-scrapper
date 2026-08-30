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
        lambda config, body: [ScrapedItem(image_url="https://example.com/a.png", title="A")],
    )
    monkeypatch.setattr(cli, "_download", lambda url: ("ZmFrZQ==", "image/png", 5))

    code = cli.main()
    out = json.loads(capsys.readouterr().out)
    assert code == 0
    assert out["tier_reached"] == 1
    assert len(out["items"]) == 1
    assert out["items"][0]["image_b64"] == "ZmFrZQ=="
    assert out["items"][0]["content_type"] == "image/png"


def test_failed_download_is_skipped_not_fatal(monkeypatch, capsys):
    from scrapers.ladder import ScrapedItem

    monkeypatch.setenv("JOB_SPEC_JSON", json.dumps({"raw_skill_md": SKILL_MD, "tier": 1}))
    monkeypatch.setattr(
        cli, "tier1_fetch",
        lambda config, body: [ScrapedItem(image_url="https://example.com/broken.png", title="Broken")],
    )
    monkeypatch.setattr(cli, "_download", lambda url: (None, "", 0))

    code = cli.main()
    out = json.loads(capsys.readouterr().out)
    assert code == 0
    assert out["items"] == []
    assert any("skipped" in d for d in out["diagnostics"])
