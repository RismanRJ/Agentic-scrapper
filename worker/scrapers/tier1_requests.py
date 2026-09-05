"""Tier 1 of the escalation ladder (design doc §3): requests + BeautifulSoup,
the cheapest option, tried first. Zero items found triggers escalation
(ladder.py) — usually means the content is JS-rendered and needs tier 2.

Selector-based extraction itself (item/image/title) lives in extract.py,
shared with tier 2 — the only difference between tiers is how the page's
HTML was obtained.
"""

from __future__ import annotations

import re
import time

import requests

from connector.schema import ConnectorConfig, PaginationType

from .extract import extract_items, find_next_page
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
    if not config.selectors.get("item"):
        return items

    min_interval = _min_interval_seconds(config.rate_limit)

    for page_num in range(config.pagination.max_pages):
        if page_num > 0 and min_interval > 0:
            time.sleep(min_interval)

        html = _get_page(page_url)
        page_items = extract_items(html, config, page_url)
        if not page_items:
            break
        items.extend(page_items)

        if config.pagination.type != PaginationType.NEXT_BUTTON:
            break
        next_url = find_next_page(html, page_url)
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

        declared = resp.encoding if "charset=" in resp.headers.get("content-type", "").lower() else None
    return _decode(b"".join(chunks), declared)


def _decode(body: bytes, declared_encoding: str | None) -> str:
    """Decode a page body without corrupting UTF-8.

    requests follows RFC 2616 and falls back to ISO-8859-1 for any text/*
    response with no charset — so a UTF-8 page served without one decodes to
    mojibake ("£" -> "Â£"). resp.apparent_encoding can't help here: it reads
    resp.content, which is gone once the body was streamed.

    So: honour a charset the server actually declared, else try UTF-8
    strictly (what the modern web overwhelmingly is) and only fall back to
    latin-1 when those bytes genuinely aren't UTF-8.
    """
    if declared_encoding:
        return body.decode(declared_encoding, errors="replace")
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return body.decode("iso-8859-1", errors="replace")
