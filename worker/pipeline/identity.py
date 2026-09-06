"""Recognising the same product across runs, and reading its price.

Both are load-bearing for change detection and both are guesswork on
someone else's markup, so both are conservative: a wrong identity invents
price drops between two different products, and a wrong price invents them
between two readings of the same one. Where the page gives nothing stable,
these return None and the record is recorded without a comparison rather
than compared against the wrong thing.
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urlparse

# Cache-busting and resizing parameters change on every deploy of a site
# without the product changing at all.
_VOLATILE_QUERY = re.compile(r"[?&](v|ver|version|t|ts|w|h|q|quality|width|height)=", re.I)

_CURRENCY_SYMBOLS = {
    "₹": "INR", "rs.": "INR", "rs": "INR", "inr": "INR",
    "$": "USD", "usd": "USD",
    "£": "GBP", "gbp": "GBP",
    "€": "EUR", "eur": "EUR",
}

# A price is digits with optional thousands separators and up to two
# decimals. Deliberately not "any number": "Save 20%" and "4.5 stars" are
# numbers on a product card too.
_PRICE_RE = re.compile(r"(\d{1,3}(?:[,\s]\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)")

_SOLD_OUT = ("sold out", "out of stock", "unavailable", "notify me", "coming soon")


def product_key(fields: dict, image_url: str | None, source_url: str | None) -> str | None:
    """A stable id for "this product", from the most durable thing available.

    Order matters. A product URL is the site's own identifier and survives
    re-photography and re-pricing. An image path is next best — on most
    storefronts it carries the SKU — but only once the volatile query
    parameters are stripped. Title is the last resort: it is stable enough
    to be useful and weak enough that two colourways can collide, which is
    why it is not tried first.
    """
    link = _first(fields, ("link", "url", "href", "product_url"))
    if link:
        path = urlparse(link).path.strip("/")
        if path:
            return "u:" + _hash(path)

    if image_url:
        path = urlparse(image_url).path.strip("/")
        if path:
            return "i:" + _hash(path)

    title = _first(fields, ("title", "name", "product_name"))
    if title:
        return "t:" + _hash(_normalize_text(title))

    return None


def parse_price(raw: str | None) -> tuple[float | None, str | None]:
    """Return (amount, currency) from a price string, or (None, None).

    Returns None rather than guessing: an unparsed price records the
    observation without a comparison, while a wrong one manufactures a
    price change that never happened — and a false "competitor dropped
    30%" is a worse product than a missing number.
    """
    if not raw:
        return None, None

    text = str(raw).strip()
    lowered = text.lower()

    currency = None
    for symbol, code in _CURRENCY_SYMBOLS.items():
        if symbol in lowered:
            currency = code
            break

    # A card often shows the sale price beside the struck-through original.
    # The first number is the one being asked for today — but never a
    # percentage: "20% OFF" sits on the same card as the price, and reading
    # it as ₹20 invents a 98% drop on a ₹1199 shirt.
    normalized = text.replace("\xa0", " ")
    match = None
    for candidate in _PRICE_RE.finditer(normalized):
        if normalized[candidate.end():candidate.end() + 1] == "%":
            continue
        match = candidate
        break
    if not match:
        return None, currency

    try:
        amount = float(match.group(1).replace(",", "").replace(" ", ""))
    except ValueError:
        return None, currency
    return amount, currency


def in_stock(fields: dict) -> bool | None:
    """None when the page says nothing about it — which is most of the time.

    Absence of the phrase is not evidence of stock, so this only reports
    False when a listing actually says so.
    """
    blob = " ".join(str(v).lower() for v in fields.values() if v)
    if any(phrase in blob for phrase in _SOLD_OUT):
        return False
    return None


def _first(fields: dict, names: tuple[str, ...]) -> str | None:
    for name in names:
        value = fields.get(name)
        if value:
            return str(value)
    return None


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]
