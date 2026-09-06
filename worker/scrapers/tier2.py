"""Tier 2 of the escalation ladder (design doc §3): JS-rendered pages.

Two engines behind one tier, tried cheapest-first:

  Obscura    ~30MB Rust engine, fast, handles most JS pages.
  Chromium   the backstop, via Playwright — only when Obscura fails or
             comes back with nothing.

The fallback exists because Obscura's engine is incomplete relative to
Chromium: on a heavy client-side app it can throw mid-execution, and the
"render" that comes back is the site's own error page. That looks like a
successful fetch to everything downstream, which is the dangerous part —
the model then gets asked to write selectors for markup that was never
there. So an empty render is treated as a failure, not a result.
"""

from __future__ import annotations

from bs4 import BeautifulSoup

from connector.schema import ConnectorConfig, PaginationType

from . import blocked, tier2_obscura, tier2_playwright
from .ladder import ScrapedItem
from .paginate import walk
from .tier2_playwright import SCROLL_STEPS

# A real page has more than this once scripts and styling are stripped.
# Sized off an observed failure: a production storefront that rendered as
# 65 characters of chrome with zero links or images.
MIN_TEXT_CHARS = 200
MIN_ELEMENTS = 5


def fetch(
    config: ConnectorConfig,
    fallback_body: str,
    *,
    proxy_url: str | None = None,
    stealth: bool = False,
    json_payloads: list[dict] | None = None,
    load_images: bool = True,
) -> list[ScrapedItem]:
    # Infinite scroll is a browser capability, so this is the tier that can
    # honour it: instead of walking URLs, scroll further for each page the
    # connector asked for and read the one grown page.
    scroll_steps = SCROLL_STEPS
    if config.pagination.type == PaginationType.INFINITE_SCROLL:
        scroll_steps = SCROLL_STEPS * config.pagination.max_pages

    def fetch_page(page_url: str) -> str:
        return render(
            page_url,
            proxy_url=proxy_url,
            stealth=stealth,
            scroll_steps=scroll_steps,
            json_payloads=json_payloads,
            load_images=load_images,
        )

    return walk(config, fetch_page)


def render(
    url: str,
    *,
    proxy_url: str | None = None,
    stealth: bool = False,
    blocked_hosts: set[str] | None = None,
    scroll_steps: int = SCROLL_STEPS,
    json_payloads: list[dict] | None = None,
    load_images: bool = True,
) -> str:
    """Render a page, escalating engines until one produces real content.

    `blocked_hosts` is filled with the hosts whose data requests failed —
    only chromium reports these, which is fine: it is the engine that runs
    when a page is heavy enough to fetch its content from an API.
    """
    attempts: list[str] = []

    if tier2_obscura.is_available():
        try:
            html = tier2_obscura._render(url, proxy_url=proxy_url, stealth=stealth)
            verdict = unusable(html)
            if verdict is None:
                return html
            attempts.append(f"obscura: {verdict}")
        except Exception as e:
            attempts.append(f"obscura failed: {str(e)[:160]}")

    if tier2_playwright.is_available():
        try:
            html = tier2_playwright.render(
                url,
                proxy_url=proxy_url,
                stealth=stealth,
                blocked_hosts=blocked_hosts,
                scroll_steps=scroll_steps,
                json_payloads=json_payloads,
                load_images=load_images,
            )
            verdict = unusable(html)
            if verdict is None:
                return html
            attempts.append(f"chromium: {verdict}")
        except Exception as e:
            attempts.append(f"chromium failed: {str(e)[:160]}")
    else:
        attempts.append("chromium not installed")

    raise RuntimeError("could not render the page — " + "; ".join(attempts))


def unusable(html: str) -> str | None:
    """Why this render is not a page, or None if it is one.

    Both failure modes have to be checked per engine, not once at the end,
    because the engines fail differently on the same URL and one of them
    often succeeds where the other cannot.

    Being refused is the case that matters most here: a bot wall is short
    but not empty — an Akamai denial carries a couple hundred characters of
    apology — so looks_empty() waves it through as a real page and the
    scrape then reports zero products with no explanation.
    """
    refused = blocked.detect(html)
    if refused:
        return refused
    if looks_empty(html):
        return "rendered an empty page"
    return None


def looks_empty(html: str) -> bool:
    """True when a render produced no usable content.

    Deliberately not just "is the string short": a crashed SPA still returns
    hundreds of KB of scripts and markup. What's missing is text and
    elements a selector could ever match.
    """
    if not html or not html.strip():
        return True

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()

    text = soup.get_text(strip=True)
    elements = len(soup.select("a")) + len(soup.select("img"))

    # BOTH must be near-zero, not either. An image gallery is legitimately
    # text-poor and an article is legitimately link-poor — treating either as
    # a failed render would send perfectly good pages to Chromium for nothing.
    # The render that actually failed had neither: 65 characters of chrome,
    # zero links, zero images.
    return len(text) < MIN_TEXT_CHARS and elements < MIN_ELEMENTS
