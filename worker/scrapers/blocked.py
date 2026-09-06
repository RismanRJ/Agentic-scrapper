"""Telling "the site refused us" apart from "we could not read the page".

These fail identically today: no products, no selectors, and an error
about selectors. But they are completely different problems with
completely different answers — one is ours to fix, and the other cannot
be fixed by any amount of better parsing, because there is no page.

Reporting the wrong one is worse than reporting nothing. A user told
"could not derive working selectors" on an Akamai block will go and
rewrite their description, try other phrasings, and conclude the product
does not work — when the honest answer is that the site turned us away at
the door.
"""

from __future__ import annotations

import re

# Phrases these pages use about themselves. Matched against visible text
# only, so a page that happens to *sell* a product called "Access Denied"
# is not mistaken for a wall.
_WALL_PHRASES = (
    "access denied",
    "you don't have permission to access",
    "attention required",  # Cloudflare
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
    "verify you are a human",
    "are you a robot",
    "unusual traffic from your computer",
    "request blocked",
    "403 forbidden",
    "pardon our interruption",  # PerimeterX / HUMAN
    "why have i been blocked",
    "ray id",  # Cloudflare block pages
)

# Vendors worth naming, because knowing which wall it is tells the user
# whether this is negotiable.
_VENDORS = (
    ("errors.edgesuite.net", "Akamai"),
    ("akamai", "Akamai"),
    ("cloudflare", "Cloudflare"),
    ("cf-ray", "Cloudflare"),
    ("perimeterx", "PerimeterX"),
    ("px-captcha", "PerimeterX"),
    ("datadome", "DataDome"),
    ("incapsula", "Imperva"),
    ("imperva", "Imperva"),
    ("recaptcha", "reCAPTCHA"),
    ("hcaptcha", "hCaptcha"),
)

# A wall says one thing. A real page says hundreds, even when most of it
# is navigation. Measured on visible text rather than bytes, because bytes
# are mostly script and vary by two orders of magnitude between sites.
MAX_WALL_TEXT = 600


def detect(html: str) -> str | None:
    """Return a human explanation if this looks like a bot wall, else None.

    Conservative on purpose: a false positive here would tell someone
    their perfectly good site is blocking us, which is its own kind of
    dead end. So a wall has to both *say* it is one and be small enough
    to be one.
    """
    if not html:
        return None

    text = _visible_text(html).lower()
    if not any(p in text for p in _WALL_PHRASES):
        return None

    # A support article about "403 Forbidden", or a product page whose copy
    # happens to say "request blocked", is a page. Telling someone their
    # own site is blocking us is its own kind of dead end.
    if len(text) > MAX_WALL_TEXT:
        return None

    lowered = html.lower()
    vendor = next((name for needle, name in _VENDORS if needle in lowered), None)

    if vendor:
        return (
            f"the site refused the request — {vendor} bot protection blocked us "
            "before the page loaded"
        )
    return "the site refused the request before the page loaded"


def _visible_text(html: str) -> str:
    without_code = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", without_code)).strip()
