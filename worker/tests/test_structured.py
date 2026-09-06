"""schema.org JSON-LD describes what a page *means*, where selectors
describe how it looks. That difference is why this is tried first: a
renamed CSS class breaks selectors and changes nothing here, and a
lazy-loaded grid has no products in its markup while its JSON-LD lists
them from the first byte.
"""

from connector.parser import parse_connector
from scrapers import structured
from scrapers.extract import extract_items

# The real shape Zara publishes, including its empty first placeholder.
ZARA = """
<html><head><script type="application/ld+json">
{"@context":"https://schema.org/","@type":"ItemList","numberOfItems":3,
 "itemListElement":[
  {"@type":"ListItem","position":0,"item":{"@type":"Product","name":"",
    "image":"https://static.zara.net/photos/blank.jpg",
    "offers":{"@type":"Offer","price":0,"priceCurrency":"INR"}}},
  {"@type":"ListItem","position":1,"item":{"@type":"Product",
    "name":"LINEN/COTTON REGULAR FIT SHIRT",
    "image":"https://static.zara.net/assets/a1.jpg",
    "offers":{"@type":"Offer","price":2950,"priceCurrency":"INR",
      "url":"https://www.zara.com/in/en/linen-p04597148.html",
      "availability":"https://schema.org/InStock"}}},
  {"@type":"ListItem","position":2,"item":{"@type":"Product",
    "name":"REGULAR FIT COTTON SHIRT",
    "image":"https://static.zara.net/assets/a2.jpg",
    "offers":{"@type":"Offer","price":4350,"priceCurrency":"INR",
      "url":"https://www.zara.com/in/en/cotton-p04703881.html"}}}]}
</script></head><body><div id="app"></div></body></html>
"""


def test_products_are_read_from_a_page_with_no_rendered_grid():
    """The body is an empty div — selectors have nothing to work with, and
    the products are there anyway."""
    records = structured.extract(ZARA)
    assert len(records) == 2
    assert records[0]["title"] == "LINEN/COTTON REGULAR FIT SHIRT"
    assert records[0]["price"] == "INR 2950"


def test_placeholder_entries_are_not_products():
    """Sites pad a list with blanks — Zara's first entry has an empty name
    and a price of 0. That is scaffolding, not a product."""
    assert all(r.get("title") for r in structured.extract(ZARA))


def test_availability_is_shortened_to_something_readable():
    records = structured.extract(ZARA)
    assert records[0]["availability"] == "InStock"


def test_product_urls_are_captured_for_identity():
    """The product URL is the site's own identifier, and the most stable
    thing change detection can key on."""
    assert structured.extract(ZARA)[0]["link"].endswith("linen-p04597148.html")


def test_a_page_with_no_structured_data_yields_nothing():
    assert structured.extract("<html><body><p>hello</p></body></html>") == []


def test_malformed_json_does_not_raise():
    html = '<script type="application/ld+json">{not json</script>'
    assert structured.extract(html) == []


def test_a_bare_product_node_is_found():
    """A detail page publishes one Product, not an ItemList."""
    html = (
        '<script type="application/ld+json">'
        '{"@type":"Product","name":"Oxford Shirt",'
        '"offers":{"@type":"Offer","price":1499,"priceCurrency":"INR"}}'
        "</script>"
    )
    assert structured.extract(html)[0]["title"] == "Oxford Shirt"


def test_graph_wrapped_products_are_found():
    html = (
        '<script type="application/ld+json">'
        '{"@context":"https://schema.org","@graph":['
        '{"@type":"WebSite","name":"Shop"},'
        '{"@type":"Product","name":"Tee","offers":{"price":499,"priceCurrency":"INR"}}]}'
        "</script>"
    )
    titles = [r["title"] for r in structured.extract(html)]
    assert titles == ["Tee"]


# --- the connector that uses it --------------------------------------------

STRUCTURED_SKILL = """---
name: zara
base_url: "https://www.zara.com/in/en/man-shirts.html"
auth: none
rate_limit: "1 req / 2s"
source: structured
pagination:
  type: none
  max_pages: 1
output_schema: [title, price, image]
allowed_actions: [read, extract]
---
"""


def test_a_structured_connector_needs_no_selectors():
    """schema.org names the fields, so there is nothing to select — and
    requiring a selector block would be requiring a lie."""
    config, _ = parse_connector(STRUCTURED_SKILL)
    assert config.selectors == {}


def test_a_dom_connector_still_requires_selectors():
    import pytest

    broken = STRUCTURED_SKILL.replace("source: structured\n", "")
    with pytest.raises(Exception):
        parse_connector(broken)


def test_extraction_through_the_normal_path():
    """Downstream cannot tell where a record came from."""
    config, _ = parse_connector(STRUCTURED_SKILL)
    items = extract_items(ZARA, config, config.base_url)
    assert len(items) == 2
    assert items[0].fields["title"] == "LINEN/COTTON REGULAR FIT SHIRT"
    assert items[0].image_url.endswith("a1.jpg")
    assert items[0].source_url.endswith("linen-p04597148.html")
