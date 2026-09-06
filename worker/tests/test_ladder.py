"""Escalation logic is testable without tiers 2-4 existing — they're
NotImplementedError stubs, and the driver must correctly treat that as
"tier unavailable, keep escalating" rather than a crash."""

from connector.parser import parse_connector
from scrapers.ladder import ScrapedItem, run_ladder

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


def _config():
    config, body = parse_connector(SKILL_MD)
    return config, body


def test_tier1_success_stops_the_ladder():
    config, body = _config()
    found = [ScrapedItem(image_url="https://example.com/a.png", fields={"title": "A"})]
    result = run_ladder(config, body, tier1_fn=lambda c, b: found)
    assert result.tier_reached == 1
    assert result.items == found
    assert result.diagnostics == []


def test_tier1_zero_items_escalates_through_unavailable_stubs():
    config, body = _config()
    result = run_ladder(config, body, tier1_fn=lambda c, b: [])
    assert result.items == []
    assert result.tier_reached == 4
    assert len(result.diagnostics) == 4  # tier1 escalation note + 3 "unavailable" notes
    assert "tier 1 returned 0 items, escalating" in result.diagnostics
    assert any("tier 2 unavailable" in d for d in result.diagnostics)
    assert any("tier 3 unavailable" in d for d in result.diagnostics)
    assert any("tier 4 unavailable" in d for d in result.diagnostics)


def test_escalates_to_tier2_when_tier1_finds_nothing():
    """The Phase 4 path: tier 1 sees a JS-rendered shell with no items, so
    the ladder escalates and tier 2 (Obscura) renders it successfully."""
    config, body = _config()
    rendered = [ScrapedItem(image_url="https://example.com/js-rendered.png", fields={"title": "Rendered"})]

    result = run_ladder(
        config, body,
        tier1_fn=lambda c, b: [],
        tier2_fn=lambda c, b: rendered,
    )
    assert result.tier_reached == 2
    assert result.items == rendered
    assert "tier 1 returned 0 items, escalating" in result.diagnostics


def test_tier2_not_used_when_tier1_succeeds():
    """Tier 2 costs a whole browser engine invocation — it must not run at
    all when the cheap tier already produced items."""
    config, body = _config()
    tier1_items = [ScrapedItem(image_url="https://example.com/cheap.png", fields={"title": "Cheap"})]

    def tier2_must_not_run(c, b):
        raise AssertionError("tier 2 must not run when tier 1 succeeded")

    result = run_ladder(config, body, tier1_fn=lambda c, b: tier1_items, tier2_fn=tier2_must_not_run)
    assert result.tier_reached == 1
    assert result.items == tier1_items


def test_tier1_exception_other_than_notimplemented_propagates():
    """Still true, but now it propagates *after* the other tiers have been
    tried rather than instead of trying them. A real error still surfaces;
    it just no longer denies the higher tiers their turn first."""
    config, body = _config()

    def boom(c, b):
        raise RuntimeError("network exploded")

    try:
        run_ladder(config, body, tier1_fn=boom)
    except RuntimeError as e:
        assert "network exploded" in str(e)
    else:
        raise AssertionError("expected RuntimeError to propagate, not be swallowed")


def test_a_failing_tier_escalates_instead_of_killing_the_job():
    """The premise of a ladder. A site that answers a plain request with
    403 and renders fine in a browser engine was ending the run at tier 1,
    before the engine that handles it was ever tried."""
    def tier1_forbidden(config, body):
        raise RuntimeError("403 Client Error: Forbidden")

    config, body = parse_connector(SKILL_MD)
    result = run_ladder(
        config,
        body,
        tier1_fn=tier1_forbidden,
        tier2_fn=lambda c, b: [ScrapedItem(fields={"title": "Shirt"}, image_url=None, source_url="u")],
    )
    assert result.tier_reached == 2
    assert len(result.items) == 1
    assert any("tier 1 failed" in d for d in result.diagnostics)


def test_the_last_tier_failing_still_surfaces():
    """By then there is nothing to escalate to, and swallowing it would
    report an empty scrape with no reason."""
    import pytest

    def boom(config, body):
        raise RuntimeError("everything is broken")

    config, body = parse_connector(SKILL_MD)
    with pytest.raises(RuntimeError):
        run_ladder(config, body, tier1_fn=boom, tier2_fn=boom, tier3_fn=boom)
