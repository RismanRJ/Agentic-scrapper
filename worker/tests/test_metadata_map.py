"""Everything except derive_mapping() is credential-free and tested here.

REAL_PAYLOAD is a verbatim trim of what tier 2 actually captured from
quotes.toscrape.com/scroll, and MAPPING is the mapping derived from it by
hand — same shape derive_mapping() must produce.
"""

from agents import metadata_map as mm

REAL_PAYLOAD = {
    "has_next": True,
    "page": 1,
    "quotes": [
        {
            "author": {"goodreads_link": "/author/show/9810.Albert_Einstein",
                       "name": "Albert Einstein", "slug": "Albert-Einstein"},
            "tags": ["change", "deep-thoughts"],
            "text": "The world as we have created it is a process of our thinking.",
        },
        {
            "author": {"goodreads_link": "/author/show/1077326.J_K_Rowling",
                       "name": "J.K. Rowling", "slug": "J-K-Rowling"},
            "tags": ["abilities", "choices"],
            "text": "It is our choices, Harry, that show what we truly are.",
        },
    ],
}

MAPPING = {"_items": "quotes", "title": "author.name", "description": "text", "tags": "tags"}


def test_apply_mapping_on_the_real_captured_payload():
    rows = mm.apply_mapping(REAL_PAYLOAD, MAPPING)
    assert len(rows) == 2
    assert rows[0]["title"] == "Albert Einstein"
    assert rows[0]["description"].startswith("The world as we have created it")
    assert rows[1]["title"] == "J.K. Rowling"
    assert rows[1]["tags"] == ["abilities", "choices"]


def test_validate_keeps_resolvable_expressions():
    assert mm.validate_mapping(MAPPING, REAL_PAYLOAD) == MAPPING


def test_validate_drops_hallucinated_paths():
    """A path that resolves to nothing would silently write nulls forever."""
    proposed = dict(MAPPING, price="cost.amount.value")
    valid = mm.validate_mapping(proposed, REAL_PAYLOAD)
    assert "price" not in valid
    assert valid["title"] == "author.name"


def test_validate_rejects_syntactically_invalid_expression():
    proposed = dict(MAPPING, title="this is (((not jmespath")
    assert "title" not in mm.validate_mapping(proposed, REAL_PAYLOAD)


def test_validate_rejects_mapping_whose_items_selector_finds_nothing():
    assert mm.validate_mapping({"_items": "nope", "title": "a"}, REAL_PAYLOAD) == {}


def test_apply_returns_empty_without_items_selector():
    assert mm.apply_mapping(REAL_PAYLOAD, {"title": "author.name"}) == []


def test_drift_detection():
    good = mm.apply_mapping(REAL_PAYLOAD, MAPPING)
    assert not mm.is_stale(good)

    # site renamed its fields — mapping still compiles but resolves to nulls
    drifted = mm.apply_mapping(REAL_PAYLOAD, {"_items": "quotes", "title": "writer.fullname"})
    assert mm.is_stale(drifted)
    assert mm.is_stale([])


def test_sample_trims_long_record_lists():
    big = {"quotes": [{"text": f"q{i}"} for i in range(50)]}
    assert len(mm._sample(big)) < 1000
