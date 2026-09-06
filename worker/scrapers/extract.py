"""Selector-based item extraction, shared by every DOM-based tier (tier 1's
raw HTML, tier 2's Obscura-rendered HTML, tier 3's Scrapy responses).

Every selector a connector declares becomes a field. `item` bounds one
record; `image` is special-cased to resolve an absolute URL from `src`;
everything else is extracted as text under its own name. So a connector can
scrape articles, prices, reviews or listings with no image at all — an image
is one optional field, not the reason a record exists.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup

from connector.schema import ConnectorConfig, Source

from .ladder import ScrapedItem

ITEM_SELECTOR = "item"
IMAGE_SELECTOR = "image"


def extract_items(html: str, config: ConnectorConfig, page_url: str) -> list[ScrapedItem]:
    # A structured connector reads what the page publishes about itself
    # rather than how it currently renders. Everything downstream is
    # unaware of the difference: the records look identical.
    if config.source == Source.STRUCTURED:
        return _structured_items(html, page_url)

    item_selector = config.selectors.get(ITEM_SELECTOR)
    if not item_selector:
        return []

    soup = BeautifulSoup(html, "html.parser")
    items: list[ScrapedItem] = []

    for card in soup.select(item_selector):
        fields: dict[str, str] = {}
        image_url: str | None = None

        for name, selector in config.selectors.items():
            if name == ITEM_SELECTOR:
                continue
            if name == IMAGE_SELECTOR:
                image_url = _extract_image(card, selector, page_url)
                continue
            value = _extract_text(card, selector)
            if value:
                fields[name] = value

        # A card that matched the item selector but yielded nothing is noise
        # (a layout wrapper, an empty placeholder) — not a record.
        if not fields and not image_url:
            continue
        items.append(ScrapedItem(fields=fields, image_url=image_url, source_url=page_url))

    return items


def find_next_page(html: str, page_url: str) -> str | None:
    """The next page's URL, for sites that link to it.

    `rel=next` is the reliable signal and is tried first. Failing that,
    fall back to a link whose visible text is a next-page affordance —
    plenty of listings never set rel, and a "next ›" link is unambiguous
    enough to follow when the alternative is stopping at page one.
    """
    soup = BeautifulSoup(html, "html.parser")
    next_link = soup.select_one("a[rel=next]")
    if next_link is not None and next_link.get("href"):
        return urljoin(page_url, next_link["href"])

    for link in soup.select("a[href]"):
        text = link.get_text(strip=True).lower()
        label = " ".join(
            [text, str(link.get("aria-label") or ""), str(link.get("title") or "")]
        ).lower()
        if any(m in label for m in NEXT_LABELS):
            return urljoin(page_url, link["href"])
    return None


# Matched against link text and aria-label. Deliberately narrow: "more" on
# its own matches "more info" and "read more" far more often than a pager.
NEXT_LABELS = ("next page", "next »", "next ›", "next>", "next →", "next", "›", "»", "→")


def numbered_page_url(page_url: str, page_number: int) -> str:
    """Page N of a numbered listing.

    Numbered pagination is a URL convention, not markup: the page carries
    links to 1..n but which parameter drives it is a property of the site.
    `?page=N` is overwhelmingly the common case, and if the URL already
    names a page parameter, that one is reused rather than guessed at.
    """
    parsed = urlparse(page_url)
    params = parse_qs(parsed.query, keep_blank_values=True)

    key = next((k for k in ("page", "p", "pg", "pageNumber") if k in params), "page")
    params[key] = [str(page_number)]
    return urlunparse(parsed._replace(query=urlencode(params, doseq=True)))


def _extract_image(card, image_selector: str | None, page_url: str) -> str | None:
    if not image_selector:
        return None
    img = card.select_one(image_selector)
    if img is None:
        return None
    src = img.get("src")
    if not src:
        return None
    return urljoin(page_url, src)


def _extract_text(card, selector: str | None) -> str | None:
    if not selector:
        return None
    node = card.select_one(selector)
    return node.get_text(strip=True) if node else None


def _structured_items(html: str, page_url: str) -> list[ScrapedItem]:
    """Records from schema.org JSON-LD, in the shape the DOM path produces."""
    from . import structured

    items: list[ScrapedItem] = []
    for record in structured.extract(html):
        image = record.pop("image", None)
        items.append(
            ScrapedItem(
                fields=record,
                image_url=urljoin(page_url, image) if image else None,
                source_url=record.get("link") or page_url,
            )
        )
    return items
