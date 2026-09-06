import io

import pytest

from pipeline import dedupe, normalize, palette


def _png(color=(255, 0, 0), size=(64, 64)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


# --- normalize -------------------------------------------------------------

def test_collapses_whitespace_and_drops_empties():
    out = normalize.normalize_fields({"title": "  A   long\n title ", "blank": "   ", "n": 5})
    assert out["title"] == "A long title"
    assert "blank" not in out
    assert out["n"] == 5  # non-strings pass through untouched


def test_resolves_relative_urls_only_for_url_ish_fields():
    out = normalize.normalize_fields(
        {"source_url": "/page/2", "title": "/not-a-url"},
        page_url="https://example.com/list",
    )
    assert out["source_url"] == "https://example.com/page/2"
    assert out["title"] == "/not-a-url"


def test_does_not_coerce_types():
    """Parsing '£51.77' needs currency rules; guessing corrupts data."""
    out = normalize.normalize_fields({"price": "£51.77"})
    assert out["price"] == "£51.77"


# --- dedupe ----------------------------------------------------------------

def test_content_hash_is_order_independent():
    a = dedupe.content_hash({"title": "X", "price": "1"})
    b = dedupe.content_hash({"price": "1", "title": "X"})
    assert a == b


def test_content_hash_changes_with_content():
    assert dedupe.content_hash({"title": "X"}) != dedupe.content_hash({"title": "Y"})


def test_perceptual_hash_matches_a_reencoded_copy():
    """The whole point of pHash over a byte hash: re-encoding must still
    collide."""
    original = _png()
    from PIL import Image

    buf = io.BytesIO()
    Image.open(io.BytesIO(original)).convert("RGB").save(buf, format="JPEG", quality=70)

    h1 = dedupe.perceptual_hash(original)
    h2 = dedupe.perceptual_hash(buf.getvalue())
    assert h1 and h2
    assert dedupe.hamming_distance(h1, h2) <= 5


def test_perceptual_hash_returns_none_for_non_images():
    assert dedupe.perceptual_hash(b"this is not an image") is None


def test_near_duplicate_detection():
    h = dedupe.perceptual_hash(_png())
    assert dedupe.is_near_duplicate(h, [h])
    assert not dedupe.is_near_duplicate(h, [])


def test_hamming_rejects_mismatched_lengths():
    with pytest.raises(ValueError):
        dedupe.hamming_distance("abcd", "abcdef")


# --- palette ---------------------------------------------------------------

def test_palette_finds_the_dominant_colour():
    colors = palette.extract_palette(_png(color=(255, 0, 0)))
    assert colors
    assert colors[0].startswith("#")
    r = int(colors[0][1:3], 16)
    assert r > 200  # dominant colour of a red image is red


def test_palette_returns_none_for_non_images():
    assert palette.extract_palette(b"not an image") is None


def test_notify_job_finished_never_raises(monkeypatch):
    """A run's records are already stored by the time this is called.
    Failing the job over an unsent notification would trade something that
    matters for something that doesn't."""
    import tasks

    def broken_conn():
        raise RuntimeError("database is gone")

    monkeypatch.setattr(tasks, "get_conn", broken_conn)
    tasks.notify_job_finished("00000000-0000-0000-0000-000000000000", "succeeded", "x")
