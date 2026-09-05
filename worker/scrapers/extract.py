"""Selector-based item extraction, shared by every DOM-based tier (tier 1's
raw HTML, tier 2's Obscura-rendered HTML). Given a page's final HTML plus a
connector's selectors, both tiers need exactly the same thing: find each
`item`, then pull `image`/`title` relative to it. Only how the HTML was
obtained differs between tiers.
"""

from __future__ import annotations

from urllib.parse import urljoin

from bs4 import BeautifulSoup

from connector.schema import ConnectorConfig

from .ladder import ScrapedItem


def extract_items(html: str, config: ConnectorConfig, page_url: str) -> list[ScrapedItem]:
    item_selector = config.selectors.get("item")
    if not item_selector:
        return []

    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select(item_selector)

    items: list[ScrapedItem] = []
    for card in cards:
        image_url = _extract_image(card, config.selectors.get("image"), page_url)
        if not image_url:
            continue
        title = _extract_text(card, config.selectors.get("title"))
        items.append(ScrapedItem(image_url=image_url, title=title, source_url=page_url))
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
