from agents import connector_gen as cg
from connector.parser import parse_connector

PAGE = """
<html><head><style>.x{}</style><script>var a=1;</script></head><body>
  <div class="product">
    <img src="/a.png"><h3 class="title">Widget</h3><span class="cost">£10</span>
  </div>
  <div class="product">
    <img src="/b.png"><h3 class="title">Gadget</h3><span class="cost">£20</span>
  </div>
</body></html>
"""

GOOD = {
    "name": "Test Shop",
    "item": ".product",
    "fields": {"title": ".title", "price": ".cost", "image": "img"},
    "pagination": "none",
}


def test_accepts_selectors_that_match_the_probed_page():
    validated, warnings = cg.validate_proposal(GOOD, PAGE)
    assert validated["item"] == ".product"
    assert validated["fields"]["title"] == ".title"
    assert warnings == []


def test_drops_fields_whose_selector_matches_nothing():
    """A selector that matches nothing looks fine in config and yields
    empty records forever — worse than a missing field."""
    proposal = dict(GOOD, fields={**GOOD["fields"], "rating": ".stars"})
    validated, warnings = cg.validate_proposal(proposal, PAGE)
    assert "rating" not in validated["fields"]
    assert any("rating" in w for w in warnings)
    assert "title" in validated["fields"]


def test_rejects_proposal_whose_item_selector_matches_nothing():
    validated, warnings = cg.validate_proposal(dict(GOOD, item=".nope"), PAGE)
    assert validated == {}
    assert any("matched nothing" in w for w in warnings)


def test_rejects_unsafe_selectors():
    """Only CSS gets through — nothing that means anything to a browser."""
    validated, _ = cg.validate_proposal(
        dict(GOOD, item='.product', fields={"x": "javascript:alert(1)"}), PAGE
    )
    assert validated == {}


def test_rejects_absurdly_long_selector():
    validated, _ = cg.validate_proposal(dict(GOOD, item="." + "a" * 500), PAGE)
    assert validated == {}


def test_name_is_slugified():
    validated, _ = cg.validate_proposal(GOOD, PAGE)
    assert validated["name"] == "test_shop"


def test_trim_html_removes_scripts_and_styles():
    """They're most of a page's bytes and none of its structure."""
    trimmed = cg.trim_html(PAGE)
    assert "var a=1" not in trimmed
    assert "product" in trimmed


def test_rendered_skill_md_parses_and_extracts():
    """The generated config must survive the real parser and actually work
    — end to end, not just look plausible."""
    validated, _ = cg.validate_proposal(GOOD, PAGE)
    skill_md = cg.render_skill_md(validated, "https://shop.example.com/")

    config, _ = parse_connector(skill_md)          # real Pydantic validation
    from scrapers.extract import extract_items
    items = extract_items(PAGE, config, "https://shop.example.com/")

    assert len(items) == 2
    assert items[0].fields["title"] == "Widget"
    assert items[0].fields["price"] == "£10"
    assert items[0].image_url == "https://shop.example.com/a.png"


def test_generated_connectors_never_request_escalated_actions():
    """Generation must not be a way to obtain powers review would question."""
    validated, _ = cg.validate_proposal(GOOD, PAGE)
    skill_md = cg.render_skill_md(validated, "https://shop.example.com/")
    config, _ = parse_connector(skill_md)
    assert [a.value for a in config.allowed_actions] == ["read", "extract"]


def test_normalizes_scrapy_pseudo_selectors():
    """Models reach for Scrapy syntax out of habit. The structural part is
    usually right, so recover it instead of failing the whole proposal."""
    assert cg.normalize_selector(".price::text") == ".price"
    assert cg.normalize_selector("img::attr(src)") == "img"
    assert cg.normalize_selector("a::attr-href") == "a"
    assert cg.normalize_selector(" h3 a ") == "h3 a"


def test_proposal_with_scrapy_syntax_still_validates():
    proposal = dict(GOOD, fields={"title": ".title::text", "image": "img::attr(src)"})
    validated, warnings = cg.validate_proposal(proposal, PAGE)
    assert validated["fields"] == {"title": ".title", "image": "img"}
    assert warnings == []


# --- trim_html: what the model is actually shown ---------------------------

# Header/nav chrome that dwarfs the records, which is every real storefront.
# The grid sits far past any sane character budget.
_CHROME = "".join(
    f'<div class="nav-item"><a href="/c{i}">Category {i}</a></div>' for i in range(200)
)
_CARDS = "".join(
    f'<div class="card"><img src="/p{i}.jpg"><h3>Product {i}</h3>'
    f'<span class="price">Rs. {1000 + i}</span></div>'
    for i in range(24)
)
PAGE_WITH_BURIED_GRID = f"<html><body><header>{_CHROME}</header><div class='grid'>{_CARDS}</div></body></html>"


def test_trim_html_reaches_a_grid_buried_under_chrome():
    """Truncating from the top showed only header markup, so the model wrote
    selectors for a logo. The grid is what it has to be shown."""
    out = cg.trim_html(PAGE_WITH_BURIED_GRID)
    assert "Rs. 1000" in out, "the product grid never made it into the window"
    assert "<img" in out


def test_trim_html_prefers_content_rich_repeats_over_a_longer_nav():
    """The nav repeats more times than the grid does. Count alone would pick
    it; what makes a group interesting is how much it carries."""
    out = cg.trim_html(PAGE_WITH_BURIED_GRID)
    assert "Product 0" in out
    assert "Category 0" not in out


def test_trim_html_stays_within_budget():
    assert len(cg.trim_html(PAGE_WITH_BURIED_GRID)) <= cg.MAX_HTML_CHARS


def test_trim_html_falls_back_when_nothing_repeats():
    """A one-off page still has to produce something usable."""
    out = cg.trim_html("<html><body><article><p>Just prose.</p></article></body></html>")
    assert "Just prose." in out


# --- item container: derived, not guessed -----------------------------------

def test_detect_item_selector_scopes_to_the_grid():
    sel = cg.detect_item_selector(PAGE_WITH_BURIED_GRID)
    from bs4 import BeautifulSoup
    cards = BeautifulSoup(PAGE_WITH_BURIED_GRID, "html.parser").select(sel)
    assert len(cards) == 24
    assert "Product 0" in cards[0].get_text()


def test_detect_item_selector_skips_unescapable_tailwind_classes():
    """`bg-white/40`, `z-[65]` and `md:hidden` are valid class names and
    invalid selector fragments — pasted in raw they raise or match nothing."""
    html = (
        '<div class="grid gap-2 bg-white/40 z-[65]">'
        + "".join(f'<div class="card md:hidden"><h3>P{i}</h3><span>Rs. {i}</span></div>' for i in range(5))
        + "</div>"
    )
    sel = cg.detect_item_selector(html)
    from bs4 import BeautifulSoup
    assert BeautifulSoup(html, "html.parser").select(sel), f"unusable selector: {sel}"


def test_validate_prefers_a_container_that_actually_extracts():
    """The failure this exists for: the model answers 'div.relative', which
    matches plenty of nodes and extracts nothing from any of them."""
    proposal = {
        "name": "shop",
        "item": "div",  # matches everything, including the wrappers
        "fields": {"title": "h3", "price": "span"},
        "_detected_item": cg.detect_item_selector(PAGE_WITH_BURIED_GRID),
    }
    validated, _ = cg.validate_proposal(proposal, PAGE_WITH_BURIED_GRID)
    from bs4 import BeautifulSoup
    cards = BeautifulSoup(PAGE_WITH_BURIED_GRID, "html.parser").select(validated["item"])
    populated = [c for c in cards if c.select_one("h3")]
    assert len(populated) == len(cards), "chose a container whose items are mostly empty"


def test_validate_rejects_a_proposal_that_extracts_nothing():
    proposal = {"name": "x", "item": "div", "fields": {"title": ".nope"}}
    validated, warnings = cg.validate_proposal(proposal, PAGE_WITH_BURIED_GRID)
    assert validated == {}
    assert any("no usable field selectors" in w for w in warnings)


def test_none_is_not_accepted_as_an_item_selector():
    """The model answered the pagination question in the item field. 'none'
    is valid CSS for a <none> element, so it passes every safety check and
    matches nothing — producing an error about selectors when the real
    problem was that the model had nothing to work with."""
    proposal = {"name": "x", "item": "none", "fields": {"title": "h3"}}
    validated, warnings = cg.validate_proposal(proposal, PAGE_WITH_BURIED_GRID)
    assert validated == {}
    assert warnings
