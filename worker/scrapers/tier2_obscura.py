"""Tier 2 of the escalation ladder (design doc §3): JS-rendered pages.

Uses Obscura (https://github.com/h4ckf0r0day/obscura) — a Rust headless
browser engine — instead of Playwright+Chromium as the design doc originally
specified. Rationale: our Phase 3 architecture runs one ephemeral,
resource-capped container per job, and Obscura's ~30MB footprint fits that
budget far better than bundling Chromium (200MB+) into every scrape
container. It's invoked as a one-shot CLI (`obscura fetch --dump html`)
rather than a persistent CDP server, which matches how sandboxed_scrape_cli
already runs: one short-lived process per job.

Once Obscura returns the rendered HTML, extraction is identical to tier 1 —
same selectors, same shared extract.py code. Only the fetch differs.

Two security properties this relies on, both verified against the real
binary rather than assumed from docs:
  - `--proxy` is genuinely honored (pointing it at a dead port fails the
    fetch), so all engine traffic routes through our egress-proxy allowlist
    exactly like tier 1's does.
  - Obscura blocks loopback/RFC1918/link-local by default; we never pass
    `--allow-private-network`, so its own SSRF guard stays on as one more
    layer behind the proxy and the connector-parse check.

Stealth (§6a) is a runtime `--stealth` flag, deliberately gated on the
connector's risk tier — see fetch()'s `stealth` parameter. It is NOT
enabled by default: the ladder must never silently escalate a connector
into evasion, which is the design doc's explicit rule.
"""

from __future__ import annotations

import ipaddress
import shutil
import socket
import subprocess
from urllib.parse import urlsplit, urlunsplit

from connector.schema import ConnectorConfig, PaginationType

from .extract import extract_items, find_next_page
from .ladder import ScrapedItem

OBSCURA_BIN = "obscura"
NAV_TIMEOUT_SECONDS = 30
# Bound the captured stdout the same way tier 1 bounds its response body —
# an oversized rendered page shouldn't be able to blow the container's
# memory budget just because it arrived via a subprocess instead of requests.
MAX_PAGE_BYTES = 10 * 1024 * 1024


def is_available() -> bool:
    return shutil.which(OBSCURA_BIN) is not None


def resolve_proxy_host(proxy_url: str) -> str:
    """Rewrite a proxy URL's hostname to a literal IP.

    Obscura cannot resolve the proxy's hostname inside Docker: the embedded
    DNS server lives at 127.0.0.11, and Obscura refuses to talk to loopback
    unless --allow-private-network is passed — which we will never do, since
    that would disable its own SSRF guard. Target-site hostnames are
    unaffected because *squid* resolves those, not Obscura; the proxy's own
    address is the one name Obscura has to resolve itself.

    So we resolve it here (Python's resolver does consult Docker's DNS) and
    hand Obscura a literal IP. Verified empirically: hostname form fails,
    IP form succeeds, everything else identical.
    """
    parts = urlsplit(proxy_url)
    if not parts.hostname:
        return proxy_url
    try:
        ipaddress.ip_address(parts.hostname)
        return proxy_url  # already an IP, nothing to do
    except ValueError:
        pass

    ip = socket.gethostbyname(parts.hostname)
    netloc = f"{ip}:{parts.port}" if parts.port else ip
    if parts.username:
        credentials = parts.username + (f":{parts.password}" if parts.password else "")
        netloc = f"{credentials}@{netloc}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def fetch(
    config: ConnectorConfig,
    fallback_body: str,
    *,
    proxy_url: str | None = None,
    stealth: bool = False,
) -> list[ScrapedItem]:
    if not is_available():
        raise NotImplementedError(f"{OBSCURA_BIN} binary not found on PATH")

    items: list[ScrapedItem] = []
    page_url = config.base_url
    if not config.selectors.get("item"):
        return items

    for _ in range(config.pagination.max_pages):
        html = _render(page_url, proxy_url=proxy_url, stealth=stealth)
        page_items = extract_items(html, config, page_url)
        if not page_items:
            break
        items.extend(page_items)

        # Same pagination support as tier 1. INFINITE_SCROLL would need
        # JS-driven scrolling (repeated --eval scroll + re-dump); not
        # implemented here, so it behaves as a single-page fetch — the same
        # limitation tier 1 already has, not a new regression.
        if config.pagination.type != PaginationType.NEXT_BUTTON:
            break
        next_url = find_next_page(html, page_url)
        if not next_url:
            break
        page_url = next_url

    return items


def _render(url: str, *, proxy_url: str | None, stealth: bool) -> str:
    cmd = [
        OBSCURA_BIN,
        "fetch",
        url,
        "--dump", "html",
        "--wait-until", "networkidle2",
        "--timeout", str(NAV_TIMEOUT_SECONDS),
        "--quiet",
    ]
    if proxy_url:
        cmd += ["--proxy", resolve_proxy_host(proxy_url)]
    if stealth:
        cmd.append("--stealth")

    # argv list, never a shell string — url comes from connector config and
    # must never be interpreted by a shell (same reasoning as the runner's
    # docker invocation in gateway/internal/sandboxrun).
    proc = subprocess.run(
        cmd,
        capture_output=True,
        timeout=NAV_TIMEOUT_SECONDS + 15,
        check=False,
    )
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"obscura fetch failed for {url}: {stderr[:500]}")

    if len(proc.stdout) > MAX_PAGE_BYTES:
        raise ValueError(f"rendered page exceeded {MAX_PAGE_BYTES} bytes")

    return proc.stdout.decode("utf-8", errors="replace")
