"""The pivot: records are connector-declared fields with an OPTIONAL image."""

from connector.parser import parse_connector
from scrapers.extract import extract_items


def _config(selectors: str, output_schema: str = "[title]"):
    return parse_connector(f"""---
name: t
base_url: "https://example.com/list"
auth: none
rate_limit: "1 req / 1s"
pagination:
  type: none
  max_pages: 1
selectors:
{selectors}
output_schema: {output_schema}
allowed_actions: [read, extract]
---
""")


ARTICLE_HTML = """
<html><body>
  <article class="post">
    <h2 class="headline">Interest rates hold steady</h2>
    <span class="byline">Jane Doe</span>
    <p class="lede">The central bank left rates unchanged.</p>
  </article>
  <article class="post">
    <h2 class="headline">Markets rally</h2>
    <span class="byline">John Roe</span>
    <p class="lede">Equities climbed on the news.</p>
  </article>
</body></html>
"""


def test_imageless_records_are_kept():
    """Previously these were discarded outright — an article has no <img>."""
    config, _ = _config(
        '  item: "article.post"\n  headline: ".headline"\n  byline: ".byline"\n  lede: ".lede"',
        "[headline, byline, lede]",
    )
    items = extract_items(ARTICLE_HTML, config, "https://example.com/list")

    assert len(items) == 2
    assert items[0].image_url is None
    assert items[0].fields == {
        "headline": "Interest rates hold steady",
        "byline": "Jane Doe",
        "lede": "The central bank left rates unchanged.",
    }
    assert items[1].fields["byline"] == "John Roe"


def test_every_declared_selector_becomes_a_field():
    config, _ = _config(
        '  item: "article.post"\n  headline: ".headline"\n  byline: ".byline"',
        "[headline, byline]",
    )
    items = extract_items(ARTICLE_HTML, config, "https://example.com/list")
    assert set(items[0].fields) == {"headline", "byline"}


def test_image_still_resolves_to_an_absolute_url():
    html = '<div class="card"><img src="/a.png"><span class="t">A</span></div>'
    config, _ = _config('  item: ".card"\n  image: "img"\n  title: ".t"')
    items = extract_items(html, config, "https://example.com/list")

    assert items[0].image_url == "https://example.com/a.png"
    assert items[0].fields == {"title": "A"}
    assert items[0].title == "A"  # convenience accessor still works


def test_image_only_record_is_kept():
    html = '<div class="card"><img src="/a.png"></div>'
    config, _ = _config('  item: ".card"\n  image: "img"\n  title: ".missing"')
    items = extract_items(html, config, "https://example.com/list")

    assert len(items) == 1
    assert items[0].fields == {}
    assert items[0].image_url.endswith("/a.png")


def test_empty_cards_are_not_records():
    """A layout wrapper that matched the item selector but yielded nothing."""
    html = '<div class="card"></div><div class="card"><span class="t">Real</span></div>'
    config, _ = _config('  item: ".card"\n  title: ".t"')
    items = extract_items(html, config, "https://example.com/list")

    assert len(items) == 1
    assert items[0].fields["title"] == "Real"
