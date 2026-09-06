"""Reading the structured data a page publishes about itself.

Most e-commerce emits schema.org JSON-LD — Product, ItemList, Offer — for
search engines. It is a far better extraction source than CSS selectors
and the reason is not subtle: selectors describe how a page looks today
and break when a designer renames a class, while this describes what the
page *means* and only changes when the site changes what it sells.

It also solves pages selectors cannot reach at all. A lazy-loaded grid has
no products in the markup until something scrolls, but its JSON-LD lists
them from the first byte.

Not a replacement for selectors: plenty of sites publish none, publish
only the page's own product on a detail page, or publish placeholders. So
this is tried first and falls back, and everything it returns is checked
for actually having a name and a price before it counts as a record.
"""

from __future__ import annotations

import json
import re
from typing import Iterator

_LD_BLOCK = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.I | re.S,
)


def extract(html: str, limit: int = 200) -> list[dict]:
    """Product records the page publishes about itself.

    Returns the same field names the DOM path produces, so everything
    downstream — identity, change detection, moodboards — is unaware of
    which source a record came from.
    """
    records: list[dict] = []
    seen: set[str] = set()

    for node in _products(_blocks(html)):
        record = _to_record(node)
        if record is None:
            continue
        key = record.get("link") or record.get("image") or record.get("title")
        if not key or key in seen:
            continue
        seen.add(key)
        records.append(record)
        if len(records) >= limit:
            break
    return records


def has_products(html: str) -> bool:
    return bool(extract(html, limit=1))


def _blocks(html: str) -> Iterator[object]:
    for match in _LD_BLOCK.finditer(html or ""):
        raw = match.group(1).strip()
        try:
            yield json.loads(raw)
        except (ValueError, TypeError):
            # A malformed block is common and not worth failing over — the
            # page usually publishes several.
            continue


def _products(nodes: Iterator[object], depth: int = 0) -> Iterator[dict]:
    """Walk JSON-LD looking for Product nodes.

    They arrive in several shapes: a bare Product, an ItemList of
    ListItems wrapping Products, or an @graph of mixed types. Rather than
    special-casing each, this walks and yields anything that says it is a
    Product.
    """
    if depth > 8:
        return

    for node in nodes:
        if isinstance(node, list):
            yield from _products(iter(node), depth + 1)
            continue
        if not isinstance(node, dict):
            continue

        types = node.get("@type")
        types = types if isinstance(types, list) else [types]
        if "Product" in types:
            yield node

        for key in ("@graph", "itemListElement", "item", "mainEntity", "hasPart"):
            if key in node:
                yield from _products(iter([node[key]]), depth + 1)


def _to_record(product: dict) -> dict | None:
    """One Product node as a flat record, or None if it says nothing."""
    title = _text(product.get("name"))
    offer = _first_offer(product.get("offers"))
    price = offer.get("price") if offer else None
    currency = _text(offer.get("priceCurrency")) if offer else None

    # Sites pad a list with empty placeholders — Zara's first entry is a
    # Product with an empty name and a price of 0. A record with neither a
    # name nor a real price is not a product, it is scaffolding.
    if not title and not _positive(price):
        return None

    record = {"title": title} if title else {}
    if _positive(price):
        record["price"] = f"{currency} {price}".strip() if currency else str(price)
    image = _first(product.get("image"))
    if image:
        record["image"] = image
    link = _text(product.get("url")) or (_text(offer.get("url")) if offer else "")
    if link:
        record["link"] = link
    if offer:
        availability = _text(offer.get("availability"))
        if availability:
            # "https://schema.org/InStock" -> "InStock"
            record["availability"] = availability.rsplit("/", 1)[-1]
    return record or None


def _first_offer(offers) -> dict | None:
    if isinstance(offers, dict):
        return offers
    if isinstance(offers, list):
        for offer in offers:
            if isinstance(offer, dict):
                return offer
    return None


def _first(value) -> str:
    if isinstance(value, list):
        return _first(value[0]) if value else ""
    if isinstance(value, dict):
        return _text(value.get("url") or value.get("contentUrl"))
    return _text(value)


def _text(value) -> str:
    return str(value).strip() if value not in (None, "") else ""


def _positive(price) -> bool:
    try:
        return float(price) > 0
    except (TypeError, ValueError):
        return False
