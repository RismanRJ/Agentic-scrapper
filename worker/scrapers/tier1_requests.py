"""Tier 1 of the escalation ladder (design doc §3): requests + BeautifulSoup,
the cheapest option, tried first. Zero items found triggers escalation
(ladder.py) — usually means the content is JS-rendered and needs tier 2.

Selector convention: `image` and `title` selectors are evaluated relative to
each matched `item` element (e.g. "img[src]", ".title") — not repeating the
item selector itself. The design doc's own skill.md example writes
`.pin-card img[src]` for the image selector, which would select nothing when
scoped under an already-matched `.pin-card` node; connectors should write the
relative form, matching the convention every other scraping framework
(Scrapy, BeautifulSoup) uses for per-item extraction.
"""

from __future__ import annotations

import re
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from connector.schema import ConnectorConfig, PaginationType

from .ladder import ScrapedItem

REQUEST_TIMEOUT = 15
USER_AGENT = "Mozilla/5.0 (compatible; AgenticScrapperBot/0.1)"
MAX_PAGE_BYTES = 10 * 1024 * 1024  # see _get_page() — same unbounded-body risk as image downloads

_RATE_LIMIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*req\s*/\s*(\d+(?:\.\d+)?)\s*s", re.IGNORECASE)


def _min_interval_seconds(rate_limit: str) -> float:
    """Parse "N req / Ms" (design doc §2) into a minimum seconds-between-
    requests figure. An unparseable string is treated as "no limit" rather
    than failing the job over a decorative config field."""
    match = _RATE_LIMIT_RE.search(rate_limit)
    if not match:
        return 0.0
    count, seconds = float(match.group(1)), float(match.group(2))
    if count <= 0:
        return 0.0
    return seconds / count


def fetch(config: ConnectorConfig, fallback_body: str) -> list[ScrapedItem]:
    items: list[ScrapedItem] = []
    page_url = config.base_url
    item_selector = config.selectors.get("item")
    if not item_selector:
        return items

    min_interval = _min_interval_seconds(config.rate_limit)

    for page_num in range(config.pagination.max_pages):
        if page_num > 0 and min_interval > 0:
            time.sleep(min_interval)

        html = _get_page(page_url)
        soup = BeautifulSoup(html, "html.parser")

        cards = soup.select(item_selector)
        if not cards:
            break

        for card in cards:
            image_url = _extract_image(card, config.selectors.get("image"), page_url)
            if not image_url:
                continue
            title = _extract_text(card, config.selectors.get("title"))
            items.append(ScrapedItem(image_url=image_url, title=title, source_url=page_url))

        if config.pagination.type != PaginationType.NEXT_BUTTON:
            break
        next_url = _next_page(soup, page_url)
        if not next_url:
            break
        page_url = next_url

    return items


def _get_page(url: str) -> str:
    """Streams the page response so an oversized (or malicious/misconfigured)
    target can never fully materialize in memory — the same class of bug
    fixed in sandboxed_scrape_cli.py's image _download(), just for the page
    fetch instead of the image fetch. A page over the cap raises rather than
    silently truncating: it propagates as a normal tier-1 failure (any
    exception besides NotImplementedError already surfaces as a clean job
    failure via ladder.run_ladder)."""
    with requests.get(url, timeout=REQUEST_TIMEOUT, headers={"User-Agent": USER_AGENT}, stream=True) as resp:
        resp.raise_for_status()

        content_length = resp.headers.get("content-length")
        if content_length is not None:
            try:
                declared_size = int(content_length)
            except ValueError:
                declared_size = None
            if declared_size is not None and declared_size > MAX_PAGE_BYTES:
                raise ValueError(f"page response too large ({declared_size} bytes, cap is {MAX_PAGE_BYTES})")

        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=64 * 1024):
            total += len(chunk)
            if total > MAX_PAGE_BYTES:
                raise ValueError(f"page response exceeded {MAX_PAGE_BYTES} bytes mid-stream")
            chunks.append(chunk)

        encoding = resp.encoding or "utf-8"
    return b"".join(chunks).decode(encoding, errors="replace")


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


def _next_page(soup, page_url: str) -> str | None:
    next_link = soup.select_one("a[rel=next]")
    if next_link is None or not next_link.get("href"):
        return None
    return urljoin(page_url, next_link["href"])
