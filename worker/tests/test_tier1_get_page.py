import pytest

from scrapers import tier1_requests as t1


class _FakeStreamResponse:
    def __init__(self, chunks: list[bytes], content_length: str | None = None, encoding: str | None = "utf-8"):
        self._chunks = chunks
        self.headers = {}
        if content_length is not None:
            self.headers["content-length"] = content_length
        self.encoding = encoding

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        yield from self._chunks


def test_rejects_by_content_length_header_without_reading_body(monkeypatch):
    def boom(chunk_size):
        raise AssertionError("must not iterate chunks when content-length already exceeds the cap")

    fake = _FakeStreamResponse(chunks=[], content_length=str(t1.MAX_PAGE_BYTES + 1))
    fake.iter_content = boom
    monkeypatch.setattr(t1.requests, "get", lambda *a, **k: fake)

    with pytest.raises(ValueError, match="too large"):
        t1._get_page("https://example.com/huge")


def test_aborts_mid_stream_when_no_content_length_but_actual_size_exceeds_cap(monkeypatch):
    big_chunk = b"x" * (t1.MAX_PAGE_BYTES + 1)
    fake = _FakeStreamResponse(chunks=[big_chunk], content_length=None)
    monkeypatch.setattr(t1.requests, "get", lambda *a, **k: fake)

    with pytest.raises(ValueError, match="exceeded"):
        t1._get_page("https://example.com/huge-unknown-size")


def test_succeeds_for_content_under_the_cap(monkeypatch):
    fake = _FakeStreamResponse(chunks=[b"<html><body>hi</body></html>"], content_length=None)
    monkeypatch.setattr(t1.requests, "get", lambda *a, **k: fake)

    html = t1._get_page("https://example.com/small")
    assert html == "<html><body>hi</body></html>"


def test_malformed_content_length_header_falls_through_to_streaming_check(monkeypatch):
    fake = _FakeStreamResponse(chunks=[b"ok"], content_length="not-a-number")
    monkeypatch.setattr(t1.requests, "get", lambda *a, **k: fake)

    html = t1._get_page("https://example.com/weird-header")
    assert html == "ok"
