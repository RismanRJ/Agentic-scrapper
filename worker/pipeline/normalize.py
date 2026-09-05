"""Normalize stage (design doc §4b): tidy a record's fields before storage.

Deliberately conservative — it collapses whitespace, drops empties, and
resolves relative URLs. It does NOT coerce types (parsing "£51.77" into a
number needs currency rules and per-connector context), because guessing
wrong silently corrupts data that looked fine on the way in.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin

_WHITESPACE = re.compile(r"\s+")
URL_FIELD_HINTS = ("url", "link", "href")


def normalize_fields(fields: dict, page_url: str | None = None) -> dict:
    out: dict = {}
    for key, value in fields.items():
        if not isinstance(value, str):
            out[key] = value  # already structured (list, number) — leave it
            continue

        cleaned = _WHITESPACE.sub(" ", value).strip()
        if not cleaned:
            continue  # an empty field is absence, not a value
        if page_url and _looks_like_url_field(key) and not cleaned.startswith(("http://", "https://")):
            cleaned = urljoin(page_url, cleaned)
        out[key] = cleaned
    return out


def _looks_like_url_field(key: str) -> bool:
    lowered = key.lower()
    return any(hint in lowered for hint in URL_FIELD_HINTS)
