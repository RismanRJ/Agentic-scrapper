import subprocess

import pytest

from connector.parser import parse_connector
from scrapers import tier2_obscura

SKILL_MD = """---
name: js_connector
base_url: "https://example.com/items"
auth: none
rate_limit: "1 req / 2s"
pagination:
  type: none
  max_pages: 1
selectors:
  item: ".quote"
  image: "img"
  title: ".text"
output_schema: [image_url, title]
allowed_actions: [read, extract]
---
"""

RENDERED_HTML = b"""
<html><body>
  <div class="quote"><img src="/a.png"><span class="text">Quote A</span></div>
  <div class="quote"><img src="/b.png"><span class="text">Quote B</span></div>
</body></html>
"""


def _config():
    return parse_connector(SKILL_MD)


class _Completed:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_raises_notimplemented_when_binary_missing(monkeypatch):
    config, body = _config()
    monkeypatch.setattr(tier2_obscura, "is_available", lambda: False)
    # NotImplementedError specifically, so the ladder treats it as "tier
    # unavailable, keep escalating" rather than a hard job failure.
    with pytest.raises(NotImplementedError):
        tier2_obscura.fetch(config, body)


def test_extracts_items_from_rendered_html(monkeypatch):
    config, body = _config()
    monkeypatch.setattr(tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Completed(stdout=RENDERED_HTML))

    items = tier2_obscura.fetch(config, body)
    assert len(items) == 2
    assert items[0].image_url == "https://example.com/a.png"
    assert items[0].title == "Quote A"


def test_stealth_flag_only_passed_when_requested(monkeypatch):
    config, body = _config()
    monkeypatch.setattr(tier2_obscura, "is_available", lambda: True)
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return _Completed(stdout=RENDERED_HTML)

    monkeypatch.setattr(subprocess, "run", fake_run)

    tier2_obscura.fetch(config, body, stealth=False)
    assert "--stealth" not in seen["cmd"]

    tier2_obscura.fetch(config, body, stealth=True)
    assert "--stealth" in seen["cmd"]


def test_proxy_is_passed_through(monkeypatch):
    config, body = _config()
    monkeypatch.setattr(tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(tier2_obscura.socket, "gethostbyname", lambda host: "172.19.0.2")
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return _Completed(stdout=RENDERED_HTML)

    monkeypatch.setattr(subprocess, "run", fake_run)
    tier2_obscura.fetch(config, body, proxy_url="http://egress-proxy:3128")

    assert "--proxy" in seen["cmd"]
    # Never opt out of the engine's own private-network guard.
    assert "--allow-private-network" not in seen["cmd"]


def test_proxy_hostname_is_resolved_to_ip(monkeypatch):
    # Obscura can't resolve the proxy hostname itself inside Docker (its
    # loopback guard blocks the 127.0.0.11 embedded resolver), so we hand it
    # a literal IP.
    monkeypatch.setattr(
        tier2_obscura.socket, "gethostbyname",
        lambda host: "172.19.0.2" if host == "egress-proxy" else "0.0.0.0",
    )
    assert tier2_obscura.resolve_proxy_host("http://egress-proxy:3128") == "http://172.19.0.2:3128"


def test_proxy_already_an_ip_is_left_alone(monkeypatch):
    def should_not_resolve(host):
        raise AssertionError("must not do a DNS lookup for an address that's already an IP")

    monkeypatch.setattr(tier2_obscura.socket, "gethostbyname", should_not_resolve)
    assert tier2_obscura.resolve_proxy_host("http://172.19.0.2:3128") == "http://172.19.0.2:3128"


def test_resolved_proxy_is_what_gets_passed_to_obscura(monkeypatch):
    config, body = _config()
    monkeypatch.setattr(tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(tier2_obscura.socket, "gethostbyname", lambda host: "172.19.0.2")
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return _Completed(stdout=RENDERED_HTML)

    monkeypatch.setattr(subprocess, "run", fake_run)
    tier2_obscura.fetch(config, body, proxy_url="http://egress-proxy:3128")

    assert "http://172.19.0.2:3128" in seen["cmd"]
    assert "http://egress-proxy:3128" not in seen["cmd"]


ASSETS_NDJSON = b"""{"url":"https://example.com/static/app.js","type":"script"}
{"url":"https://example.com/api/products?page=1","type":"fetch"}
{"url":"https://example.com/api/reviews","type":"xhr"}
"""


def test_capture_network_json_only_replays_xhr_and_fetch(monkeypatch):
    monkeypatch.setattr(tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Completed(stdout=ASSETS_NDJSON))
    fetched = []

    def fake_get_page(url):
        fetched.append(url)
        return '{"ok": true}'

    monkeypatch.setattr(tier2_obscura, "_get_page", fake_get_page)

    payloads = tier2_obscura.capture_network_json("https://example.com/")

    # the script asset must not be replayed — only fetch/xhr
    assert fetched == [
        "https://example.com/api/products?page=1",
        "https://example.com/api/reviews",
    ]
    assert len(payloads) == 2
    assert payloads[0]["url"] == "https://example.com/api/products?page=1"
    assert payloads[0]["body"] == '{"ok": true}'


def test_capture_skips_non_json_responses(monkeypatch):
    monkeypatch.setattr(tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Completed(stdout=ASSETS_NDJSON))
    monkeypatch.setattr(tier2_obscura, "_get_page", lambda url: "<html>not json</html>")

    assert tier2_obscura.capture_network_json("https://example.com/") == []


def test_capture_failure_never_raises(monkeypatch):
    """Metadata capture is a bonus — it must never fail the scrape job."""
    monkeypatch.setattr(tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Completed(stdout=ASSETS_NDJSON))

    def boom(url):
        raise RuntimeError("endpoint exploded")

    monkeypatch.setattr(tier2_obscura, "_get_page", boom)
    assert tier2_obscura.capture_network_json("https://example.com/") == []


def test_capture_respects_max_payloads(monkeypatch):
    monkeypatch.setattr(tier2_obscura, "is_available", lambda: True)
    many = b"\n".join(
        b'{"url":"https://example.com/api/%d","type":"fetch"}' % i for i in range(10)
    )
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Completed(stdout=many))
    monkeypatch.setattr(tier2_obscura, "_get_page", lambda url: "{}")

    payloads = tier2_obscura.capture_network_json("https://example.com/", max_payloads=3)
    assert len(payloads) == 3


def test_nonzero_exit_raises_with_stderr(monkeypatch):
    config, body = _config()
    monkeypatch.setattr(tier2_obscura, "is_available", lambda: True)
    monkeypatch.setattr(
        subprocess, "run",
        lambda *a, **k: _Completed(returncode=1, stderr=b"navigation timed out"),
    )
    with pytest.raises(RuntimeError, match="navigation timed out"):
        tier2_obscura.fetch(config, body)


def test_oversized_rendered_page_rejected(monkeypatch):
    config, body = _config()
    monkeypatch.setattr(tier2_obscura, "is_available", lambda: True)
    huge = b"x" * (tier2_obscura.MAX_PAGE_BYTES + 1)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Completed(stdout=huge))

    with pytest.raises(ValueError, match="exceeded"):
        tier2_obscura.fetch(config, body)
