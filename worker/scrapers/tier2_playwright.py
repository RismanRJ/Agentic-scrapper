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


def render(url: str, *, proxy_url: str | None = None, stealth: bool = False) -> str:
    """Return the page's HTML after Chromium has run its JavaScript."""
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
            page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            try:
                page.wait_for_load_state("networkidle", timeout=NAV_TIMEOUT_MS)
            except Exception:
                # An analytics socket that never goes idle shouldn't cost us
                # the page — take what rendered.
                pass

            _scroll(page)
            page.wait_for_timeout(SETTLE_MS)
            return page.content()
        finally:
            browser.close()


def _scroll(page) -> None:
    """Nudge lazy-loaded listings into the DOM."""
    for _ in range(SCROLL_STEPS):
        try:
            page.evaluate("window.scrollBy(0, document.body.scrollHeight)")
            page.wait_for_timeout(SCROLL_PAUSE_MS)
        except Exception:
            return
