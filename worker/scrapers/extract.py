"""Selector-based item extraction, shared by every DOM-based tier (tier 1's
raw HTML, tier 2's Obscura-rendered HTML, tier 3's Scrapy responses).

Every selector a connector declares becomes a field. `item` bounds one
record; `image` is special-cased to resolve an absolute URL from `src`;
everything else is extracted as text under its own name. So a connector can
scrape articles, prices, reviews or listings with no image at all — an image
is one optional field, not the reason a record exists.
"""

from __future__ import annotations

from urllib.parse import urljoin

from bs4 import BeautifulSoup

from connector.schema import ConnectorConfig

from .ladder import ScrapedItem

ITEM_SELECTOR = "item"
IMAGE_SELECTOR = "image"


def extract_items(html: str, config: ConnectorConfig, page_url: str) -> list[ScrapedItem]:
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
    soup = BeautifulSoup(html, "html.parser")
    next_link = soup.select_one("a[rel=next]")
    if next_link is None or not next_link.get("href"):
        return None
    return urljoin(page_url, next_link["href"])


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
