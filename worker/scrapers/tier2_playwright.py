"""Chromium fallback for tier 2.

Obscura handles most JS pages at a fraction of Chromium's weight, but its
engine is incomplete relative to Chromium — a heavy client-side app can
throw while executing, leaving the site's own error page instead of
content. Real Chromium is the backstop for exactly those.

Only reached when Obscura fails or renders nothing (see tier2.render), so
the common path never pays for it.
"""

from __future__ import annotations

NAV_TIMEOUT_MS = 45_000
# Client-rendered listings often only populate on scroll, and the content
# that matters is usually a screenful or two down.
SCROLL_STEPS = 3
SCROLL_PAUSE_MS = 700
SETTLE_MS = 1_500


def is_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401

        return True
    except Exception:
        return False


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
    """Return the page's HTML after Chromium has run its JavaScript.

    `blocked_hosts`, when given, collects the hosts whose XHR/fetch calls
    failed. On a client-rendered listing that set is the difference between
    a page and an empty state: the products come from an API on another
    domain, the egress allowlist refuses it, and the site renders its own
    "nothing here" screen with no indication of why.

    `json_payloads`, when given, collects the JSON this page's own
    JavaScript fetched (§7). This is the better source: a listing API
    returns `category`, `mrp`, `sizes` and `in_stock` as fields, where the
    rendered markup shows a subset styled into divs. Reading the real
    response body — rather than replaying the endpoint, which is all
    obscura can do — means session cookies and POST endpoints work too.
    """
    from playwright.sync_api import sync_playwright

    launch: dict = {
        "args": [
            # Required in a container: no user namespace to sandbox into, and
            # the job is already inside our own locked-down sandbox (§6).
            "--no-sandbox",
            "--disable-dev-shm-usage",
        ]
    }
    if proxy_url:
        launch["proxy"] = {"server": proxy_url}

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch)
        try:
            context = browser.new_context(
                # Stealth stays gated on the connector's risk tier (§6a) —
                # a default render advertises itself honestly.
                user_agent=(
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                )
                if stealth
                else "Mozilla/5.0 (compatible; AgenticScrapperBot/0.1)",
                viewport={"width": 1440, "height": 1000},
            )
            page = context.new_page()
            if not load_images:
                # The image URLs still appear in the DOM, which is all the
                # extractor needs — this only declines to fetch the bytes.
                # On a 50-product grid that is most of the page's weight.
                page.route(
                    "**/*",
                    lambda route: route.abort()
                    if route.request.resource_type in ("image", "media", "font")
                    else route.continue_(),
                )
            if blocked_hosts is not None:
                page.on("requestfailed", lambda r: _note_failed(r, blocked_hosts))
            if json_payloads is not None:
                page.on("response", lambda r: _note_json(r, json_payloads))
            page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            try:
                page.wait_for_load_state("networkidle", timeout=NAV_TIMEOUT_MS)
            except Exception:
                # An analytics socket that never goes idle shouldn't cost us
                # the page — take what rendered.
                pass

            _scroll(page, scroll_steps)
            page.wait_for_timeout(SETTLE_MS)
            return page.content()
        finally:
            browser.close()


# Bounded on both axes: a listing page can fire dozens of XHRs, and one
# catalogue response can be megabytes. What is needed downstream is the
# SHAPE, so a few truncated samples answer the question as well as all of
# them would, at a fraction of the memory and the token budget.
MAX_JSON_PAYLOADS = 8
MAX_JSON_BYTES = 512 * 1024


def _note_json(response, sink: list[dict]) -> None:
    """Record a JSON response the page fetched for itself."""
    if len(sink) >= MAX_JSON_PAYLOADS:
        return
    try:
        if response.request.resource_type not in ("xhr", "fetch"):
            return
        if "json" not in (response.headers.get("content-type") or "").lower():
            return
        body = response.body()
        if not body or len(body) > MAX_JSON_BYTES:
            return
        import json as _json

        sink.append({"url": response.url, "json": _json.loads(body)})
    except Exception:
        # A body can be gone by the time this runs (redirects, aborted
        # requests). Never let capture take down a render that worked.
        return


def _note_failed(request, sink: set[str]) -> None:
    """Record the host of a failed data request.

    Only xhr/fetch: a blocked tracking pixel or font is noise here, and the
    question this answers is "what data did the page need and not get".
    """
    if request.resource_type not in ("xhr", "fetch"):
        return
    from urllib.parse import urlparse

    host = urlparse(request.url).hostname
    if host:
        sink.add(host)


def _scroll(page, steps: int = SCROLL_STEPS) -> None:
    """Nudge lazy-loaded listings into the DOM.

    Stops early when the page stops growing: an infinite-scroll listing
    that has reached its end keeps answering scrolls without adding
    anything, and there is no point paying for the remaining rounds.
    """
    last_height = 0
    for _ in range(steps):
        try:
            page.evaluate("window.scrollBy(0, document.body.scrollHeight)")
            page.wait_for_timeout(SCROLL_PAUSE_MS)
            height = page.evaluate("document.body.scrollHeight") or 0
            if height <= last_height:
                return
            last_height = height
        except Exception:
            return
