"""Pagination declared but not implemented is the worst of both worlds: the
config validates, the job succeeds, and it quietly returns page one. These
tests exist because that is exactly what shipped.
"""

from connector.parser import parse_connector
from scrapers.extract import numbered_page_url
from scrapers.paginate import walk


def skill(pag_type: str, max_pages: int, base="https://shop.test/list") -> str:
    return f"""---
name: shop
base_url: "{base}"
auth: none
rate_limit: "1 req / 0s"
pagination:
  type: {pag_type}
  max_pages: {max_pages}
selectors:
  item: ".card"
  title: "h3"
output_schema: [title]
allowed_actions: [read, extract]
---
"""


def page(titles, next_href=None):
    cards = "".join(f'<div class="card"><h3>{t}</h3></div>' for t in titles)
    nxt = f'<a rel="next" href="{next_href}">next</a>' if next_href else ""
    return f"<html><body>{cards}{nxt}</body></html>"


def test_none_reads_a_single_page():
    config, _ = parse_connector(skill("none", 5))
    seen = []
    items = walk(config, lambda u: seen.append(u) or page(["a", "b"]))
    assert len(seen) == 1
    assert len(items) == 2


def test_next_button_follows_the_link():
    config, _ = parse_connector(skill("next_button", 3))
    pages = {
        "https://shop.test/list": page(["a"], "/list?p=2"),
        "https://shop.test/list?p=2": page(["b"], "/list?p=3"),
        "https://shop.test/list?p=3": page(["c"]),
    }
    items = walk(config, lambda u: pages[u])
    assert [i.fields["title"] for i in items] == ["a", "b", "c"]


def test_numbered_walks_the_page_parameter():
    """The strategy that used to stop dead after page one."""
    config, _ = parse_connector(skill("numbered", 3))
    seen = []

    def fetch(u):
        seen.append(u)
        return page([f"item-{len(seen)}"])

    items = walk(config, fetch)
    assert seen == [
        "https://shop.test/list",
        "https://shop.test/list?page=2",
        "https://shop.test/list?page=3",
    ]
    assert len(items) == 3


def test_max_pages_is_a_hard_stop():
    config, _ = parse_connector(skill("numbered", 2))
    seen = []
    walk(config, lambda u: seen.append(u) or page([f"x{len(seen)}"]))
    assert len(seen) == 2


def test_a_listing_that_ignores_the_page_parameter_stops_instead_of_looping():
    """Plenty of sites serve page 1 for any ?page=. Without duplicate
    detection that is max_pages copies of the same records."""
    config, _ = parse_connector(skill("numbered", 10))
    calls = []
    items = walk(config, lambda u: calls.append(u) or page(["always", "the", "same"]))
    assert len(calls) == 2, "should stop as soon as a page adds nothing new"
    assert len(items) == 3


def test_partial_overlap_keeps_only_the_new_records():
    """Listings shift under you as stock changes, so consecutive pages
    genuinely share records. Sharing some is not the same as ending."""
    config, _ = parse_connector(skill("numbered", 3))
    pages = iter([page(["a", "b"]), page(["b", "c"]), page(["c", "d"])])
    items = walk(config, lambda u: next(pages))
    assert [i.fields["title"] for i in items] == ["a", "b", "c", "d"]


def test_next_button_stops_when_the_link_points_at_itself():
    config, _ = parse_connector(skill("next_button", 5))
    items = walk(config, lambda u: page(["a"], "/list"))
    assert len(items) == 1


def test_infinite_scroll_without_a_browser_says_so():
    config, _ = parse_connector(skill("infinite_scroll", 4))
    diagnostics: list[str] = []
    walk(config, lambda u: page(["a"]), diagnostics)
    assert any("infinite scroll" in d for d in diagnostics)


# --- numbered_page_url ------------------------------------------------------

def test_numbered_url_adds_a_page_parameter():
    assert numbered_page_url("https://x.test/list", 3) == "https://x.test/list?page=3"


def test_numbered_url_reuses_the_parameter_already_present():
    """Guessing ?page= when the site uses ?p= silently fetches page 1 again."""
    assert numbered_page_url("https://x.test/list?p=1", 4) == "https://x.test/list?p=4"


def test_numbered_url_preserves_other_query_parameters():
    out = numbered_page_url("https://x.test/list?sort=new&page=1", 2)
    assert "sort=new" in out and "page=2" in out
