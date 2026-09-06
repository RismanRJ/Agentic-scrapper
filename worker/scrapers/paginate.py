"""Walking a listing across pages (design doc §2, `pagination`).

Every tier used to carry its own copy of this loop, and every copy broke
out immediately unless the type was `next_button` — so `numbered` and
`infinite_scroll` parsed, validated, and then silently scraped exactly one
page. A connector could ask for fifty and get one with nothing to say so.

One walker now, shared by tiers 1 and 2, with the strategies actually
implemented:

  none             one page, as asked.
  next_button      follow the page's own next link.
  numbered         drive ?page=N until a page adds nothing new.
  infinite_scroll  the browser tier scrolls; without one, the first page is
                   all there is, and that is reported rather than hidden.
"""

from __future__ import annotations

from collections.abc import Callable

from connector.schema import ConnectorConfig, PaginationType, Source

from .extract import extract_items, find_next_page, numbered_page_url
from .ladder import ScrapedItem

# Identity is by source URL + fields: a listing that ignores an out-of-range
# ?page= happily serves page 1 forever, and without this the walker would
# collect the same records max_pages times.
def _key(item: ScrapedItem) -> tuple:
    return (item.image_url or "", tuple(sorted(item.fields.items())))


def walk(
    config: ConnectorConfig,
    fetch_page: Callable[[str], str],
    diagnostics: list[str] | None = None,
) -> list[ScrapedItem]:
    """Collect records across pages using the connector's strategy."""
    items: list[ScrapedItem] = []
    if config.source == Source.DOM and not config.selectors.get("item"):
        return items

    seen: set[tuple] = set()
    page_url = config.base_url
    pages = config.pagination.max_pages

    for page_number in range(1, pages + 1):
        if page_number > 1 and config.pagination.type == PaginationType.NUMBERED:
            page_url = numbered_page_url(config.base_url, page_number)

        html = fetch_page(page_url)
        page_items = extract_items(html, config, page_url)

        fresh = [i for i in page_items if _key(i) not in seen]
        if not fresh:
            # Either the listing ended or it is serving the same page again.
            # Both mean stop; continuing would just re-fetch page 1.
            break
        seen.update(_key(i) for i in fresh)
        items.extend(fresh)

        if config.pagination.type == PaginationType.NONE:
            break
        if config.pagination.type == PaginationType.NEXT_BUTTON:
            next_url = find_next_page(html, page_url)
            if not next_url or next_url == page_url:
                break
            page_url = next_url

    if (
        config.pagination.type == PaginationType.INFINITE_SCROLL
        and diagnostics is not None
        and pages > 1
    ):
        diagnostics.append(
            "infinite scroll needs a browser tier; only the first page was read"
        )
    return items
