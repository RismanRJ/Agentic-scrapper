import pytest

from scrapers import tier1_requests as t1


class _FakeStreamResponse:
    def __init__(self, chunks: list[bytes], content_length: str | None = None,
                 encoding: str | None = "utf-8", content_type: str | None = None,
                 apparent_encoding: str = "utf-8"):
        self._chunks = chunks
        self.headers = {}
        if content_length is not None:
            self.headers["content-length"] = content_length
        if content_type is not None:
            self.headers["content-type"] = content_type
        self.encoding = encoding
        self.apparent_encoding = apparent_encoding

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


def test_utf8_page_without_a_charset_header_is_not_mojibaked(monkeypatch):
    """requests falls back to ISO-8859-1 when no charset is declared (RFC
    2616), which silently corrupts UTF-8 pages: "£51.77" -> "Â£51.77"."""
    body = "£51.77".encode("utf-8")
    fake = _FakeStreamResponse(
        chunks=[body],
        content_type="text/html",          # no charset= at all
        encoding="ISO-8859-1",             # what requests would guess
        apparent_encoding="utf-8",
    )
    monkeypatch.setattr(t1.requests, "get", lambda *a, **k: fake)

    assert t1._get_page("https://example.com/p") == "£51.77"


def test_decoder_prefers_utf8_when_nothing_is_declared():
    assert t1._decode("£51.77".encode("utf-8"), None) == "£51.77"


def test_decoder_falls_back_to_latin1_only_for_non_utf8_bytes():
    """latin-1 is the fallback, never the default — these bytes are not
    valid UTF-8, so the fallback is the only way to read them."""
    body = "café".encode("iso-8859-1")
    with pytest.raises(UnicodeDecodeError):
        body.decode("utf-8")          # precondition: genuinely not UTF-8
    assert t1._decode(body, None) == "café"


def test_declared_charset_is_respected(monkeypatch):
    body = "café".encode("iso-8859-1")
    fake = _FakeStreamResponse(
        chunks=[body],
        content_type="text/html; charset=iso-8859-1",
        encoding="iso-8859-1",
        apparent_encoding="utf-8",         # must NOT win over the declared one
    )
    monkeypatch.setattr(t1.requests, "get", lambda *a, **k: fake)

    assert t1._get_page("https://example.com/p") == "café"
