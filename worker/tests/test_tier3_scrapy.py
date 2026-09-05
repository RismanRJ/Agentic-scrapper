import json
import subprocess

import pytest

from connector.parser import parse_connector
from scrapers import tier3_scrapy

SKILL_MD = """---
name: crawl_connector
base_url: "https://example.com/list"
auth: none
rate_limit: "1 req / 2s"
pagination:
  type: next_button
  max_pages: 5
selectors:
  item: ".card"
  image: "img"
  title: ".title"
output_schema: [image_url, title]
allowed_actions: [read, extract]
---
"""


def _config():
    return parse_connector(SKILL_MD)


class _Completed:
    def __init__(self, returncode=0, stderr=b""):
        self.returncode = returncode
        self.stdout = b""
        self.stderr = stderr


def test_requires_raw_skill_md(monkeypatch):
    """Without the source the subprocess has nothing to re-parse — must be
    NotImplementedError so the ladder escalates rather than failing the job."""
    config, body = _config()
    with pytest.raises(NotImplementedError):
        tier3_scrapy.fetch(config, body)


def test_returns_items_written_by_the_spider(monkeypatch):
    config, body = _config()

    def fake_run(cmd, **kwargs):
        # the runner writes results to OUTPUT_PATH, not stdout
        with open(kwargs["env"]["OUTPUT_PATH"], "w") as f:
            json.dump(
                [{"fields": {"title": "A"}, "image_url": "https://example.com/a.png",
                  "source_url": "https://example.com/list"}],
                f,
            )
        return _Completed()

    monkeypatch.setattr(subprocess, "run", fake_run)
    items = tier3_scrapy.fetch(config, body, raw_skill_md=SKILL_MD)

    assert len(items) == 1
    assert items[0].image_url == "https://example.com/a.png"
    assert items[0].title == "A"


def test_rate_limit_is_passed_to_the_spider(monkeypatch):
    config, body = _config()
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["spec"] = json.loads(kwargs["env"]["JOB_SPEC_JSON"])
        with open(kwargs["env"]["OUTPUT_PATH"], "w") as f:
            json.dump([], f)
        return _Completed()

    monkeypatch.setattr(subprocess, "run", fake_run)
    tier3_scrapy.fetch(config, body, raw_skill_md=SKILL_MD)

    # "1 req / 2s" -> 2.0s between requests
    assert seen["spec"]["rate_limit_seconds"] == 2.0
    assert seen["spec"]["obey_robots"] is True


def test_crawl_failure_raises_with_stderr(monkeypatch):
    config, body = _config()
    monkeypatch.setattr(
        subprocess, "run",
        lambda cmd, **kw: _Completed(returncode=1, stderr=b"spider blew up"),
    )
    with pytest.raises(RuntimeError, match="spider blew up"):
        tier3_scrapy.fetch(config, body, raw_skill_md=SKILL_MD)


def test_missing_output_file_is_empty_not_an_error(monkeypatch):
    config, body = _config()
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: _Completed())
    assert tier3_scrapy.fetch(config, body, raw_skill_md=SKILL_MD) == []


def test_settings_encode_the_politeness_stack():
    from scrapers.tier3_scrapy.spider_runner import build_settings

    s = build_settings(2.0, max_pages=5, obey_robots=True)
    assert s["DOWNLOAD_DELAY"] == 2.0
    assert s["AUTOTHROTTLE_ENABLED"] is True
    assert s["RETRY_ENABLED"] is True
    assert 429 in s["RETRY_HTTP_CODES"]
    assert s["CLOSESPIDER_PAGECOUNT"] == 5
    assert s["ROBOTSTXT_OBEY"] is True
