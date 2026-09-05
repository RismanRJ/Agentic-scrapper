"""Tests for the §4b ML stages that don't need torch installed.

The model calls themselves are exercised live against worker-ml; what's
checked here is the logic around them — text flattening, and the failure
posture of both stages (which is the part that matters for correctness).
"""

from pipeline import embed, moderate


# --- text flattening -------------------------------------------------------

def test_text_for_item_includes_keys_not_just_values():
    """"author: Albert Einstein" carries more signal than the bare name, and
    keeps records comparable across connectors that name things differently."""
    text = embed.text_for_item({"author": "Albert Einstein", "quote": "The world..."})
    assert "author: Albert Einstein" in text
    assert "quote: The world..." in text


def test_text_for_item_flattens_lists():
    text = embed.text_for_item({"tags": ["change", "thinking"]})
    assert "tags: change, thinking" in text


def test_text_for_item_skips_empties():
    assert embed.text_for_item({"a": "", "b": "   ", "c": []}) == ""


def test_text_for_item_on_empty_fields():
    assert embed.text_for_item({}) == ""


# --- failure posture -------------------------------------------------------

def test_embed_image_returns_none_on_junk_bytes():
    """A record whose image won't decode still stores fine — it just has no
    vector, rather than failing the whole enrichment."""
    assert embed.embed_image(b"definitely not an image") is None


def test_embed_text_returns_none_for_empty_input():
    assert embed.embed_text("") is None
    assert embed.embed_text("   ") is None


def test_moderation_fails_closed_not_open():
    """The important one: an error must NOT return 'clean'. Failing open
    would publish exactly the content moderation exists to catch."""
    verdict = moderate.classify_image(b"not a decodable image")
    assert verdict == moderate.PENDING
    assert verdict != moderate.CLEAN


def test_moderation_threshold_is_conservative():
    """False positives only hide an image; false negatives publish it."""
    assert 0 < moderate.FLAG_THRESHOLD < 1


def test_embedding_dim_matches_the_schema():
    """item_embeddings is vector(512); a mismatch fails at insert time."""
    assert embed.EMBEDDING_DIM == 512
