"""An image CDN behind bot protection answers a bare HTTP client with 403
even from an IP and a page it just served happily. Measured on one:

    requests   403      497 bytes
    chromium   200   19,795 bytes
    obscura    200   19,795 bytes

So assets escalate the same way pages do — but only in batches, because a
browser costs seconds to start and nothing per request afterwards.
"""

from scrapers import assets


def test_cheapest_engine_is_used_when_it_works(monkeypatch):
    def must_not_run(*a, **k):
        raise AssertionError("a browser must not start when plain HTTP worked")

    monkeypatch.setattr(assets, "_via_requests",
                        lambda urls, cap: {u: assets.Downloaded(b"x", "image/jpeg", "requests") for u in urls})
    monkeypatch.setattr(assets, "_via_chromium", must_not_run)
    monkeypatch.setattr(assets, "_via_obscura", must_not_run)

    got = assets.download_all(["https://cdn.test/a.jpg"], max_item_bytes=1000)
    assert got["https://cdn.test/a.jpg"].via == "requests"


def test_only_the_refused_images_escalate(monkeypatch):
    """The batch matters: two of three succeed cheaply, and the browser is
    asked for exactly the one that did not."""
    urls = ["https://cdn.test/a.jpg", "https://cdn.test/b.jpg", "https://cdn.test/c.jpg"]
    asked: list[list[str]] = []

    monkeypatch.setattr(assets, "_via_requests",
                        lambda u, cap: {x: assets.Downloaded(b"x", "image/jpeg", "requests") for x in u[:2]})

    def chromium(batch, cap, proxy, stealth):
        asked.append(list(batch))
        return {x: assets.Downloaded(b"y", "image/jpeg", "chromium") for x in batch}

    monkeypatch.setattr(assets, "_via_chromium", chromium)
    got = assets.download_all(urls, max_item_bytes=1000)

    assert asked == [["https://cdn.test/c.jpg"]]
    assert got["https://cdn.test/c.jpg"].via == "chromium"


def test_obscura_is_the_last_resort(monkeypatch):
    monkeypatch.setattr(assets, "_via_requests", lambda u, cap: {})
    monkeypatch.setattr(assets, "_via_chromium", lambda u, cap, p, s: {})
    monkeypatch.setattr(assets, "_via_obscura",
                        lambda u, cap, p, s: {x: assets.Downloaded(b"z", "image/jpeg", "obscura") for x in u})

    got = assets.download_all(["https://cdn.test/a.jpg"], max_item_bytes=1000)
    assert got["https://cdn.test/a.jpg"].via == "obscura"


def test_an_engine_that_explodes_does_not_stop_the_chain(monkeypatch):
    """Playwright may not be installed at all. That is a reason to try the
    next engine, not to lose every image."""
    def boom(*a, **k):
        raise RuntimeError("no browser here")

    monkeypatch.setattr(assets, "_via_requests", lambda u, cap: {})
    monkeypatch.setattr(assets, "_via_chromium", boom)
    monkeypatch.setattr(assets, "_via_obscura",
                        lambda u, cap, p, s: {x: assets.Downloaded(b"z", "image/jpeg", "obscura") for x in u})

    got = assets.download_all(["https://cdn.test/a.jpg"], max_item_bytes=1000)
    assert got["https://cdn.test/a.jpg"].via == "obscura"


def test_nothing_anywhere_returns_nothing_rather_than_raising():
    """A record with no image is still a record."""
    assert assets.download_all([], max_item_bytes=1000) == {}


def test_duplicate_urls_are_fetched_once(monkeypatch):
    seen: list[list[str]] = []
    monkeypatch.setattr(assets, "_via_requests",
                        lambda u, cap: seen.append(list(u)) or {x: assets.Downloaded(b"x", "i", "requests") for x in u})
    assets.download_all(["https://cdn.test/a.jpg"] * 3, max_item_bytes=1000)
    assert seen == [["https://cdn.test/a.jpg"]]


def test_content_type_is_sniffed_when_headers_are_absent():
    """obscura streams the body without headers, so the bytes decide."""
    assert assets._sniff(b"\xff\xd8\xff\xe0rest") == "image/jpeg"
    assert assets._sniff(b"\x89PNG\r\n\x1a\nrest") == "image/png"
    assert assets._sniff(b"not an image") == "application/octet-stream"


# --- size caps -------------------------------------------------------------
#
# These moved here with the code they cover: an oversized image must never
# fully materialise in memory, so the body is streamed and abandoned the
# moment it crosses the cap.

class _FakeResponse:
    def __init__(self, chunks, headers):
        self._chunks = chunks
        self.headers = headers

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size=0):
        yield from self._chunks

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_declared_oversize_is_rejected_without_reading_the_body():
    read = []

    def chunks():
        read.append(1)
        yield b"x"

    resp = _FakeResponse(chunks(), {"content-length": "999999", "content-type": "image/png"})
    assert assets._read_capped(resp, cap=10) is None
    assert read == [], "the body must not be read once the header says it is too big"


def test_oversize_is_abandoned_mid_stream_when_no_length_is_declared():
    """A server can lie or omit content-length, so the cap is enforced
    against bytes actually arriving."""
    resp = _FakeResponse([b"x" * 8] * 4, {"content-type": "image/png"})
    assert assets._read_capped(resp, cap=10) is None


def test_content_under_the_cap_is_returned():
    resp = _FakeResponse([b"abc", b"de"], {"content-type": "image/png"})
    assert assets._read_capped(resp, cap=10) == b"abcde"
