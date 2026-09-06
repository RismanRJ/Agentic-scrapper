"""Downloading a record's image, escalating when a CDN refuses a script.

A plain HTTP client works for most images and is by far the cheapest, so
it goes first. But an image CDN sitting behind bot protection reads a bare
`requests` call for what it is — no browser TLS handshake, no browser
header order — and answers 403, even from an IP and a page the site was
perfectly happy to serve a moment earlier. Measured on one such CDN:

    requests   403      497 bytes
    chromium   200   19,795 bytes
    obscura    200   19,795 bytes

So the same escalation the page fetch already uses applies to assets.
What matters is doing it in batches: a browser costs seconds to start and
nothing per request afterwards, so it is launched once for every image
that needs it rather than once per image.
"""

from __future__ import annotations

import base64
import subprocess

import requests

from .tier2_obscura import resolve_proxy_host

DOWNLOAD_TIMEOUT = 15
OBSCURA_TIMEOUT = 45
BROWSER_TIMEOUT_MS = 25_000


class Downloaded:
    __slots__ = ("content", "content_type", "via")

    def __init__(self, content: bytes, content_type: str, via: str):
        self.content = content
        self.content_type = content_type
        self.via = via


def download_all(
    urls: list[str],
    *,
    max_item_bytes: int,
    proxy_url: str | None = None,
    stealth: bool = False,
    diagnostics: list[str] | None = None,
) -> dict[str, Downloaded]:
    """Fetch every URL, escalating engines only for the ones that need it."""
    out: dict[str, Downloaded] = {}
    pending = [u for u in dict.fromkeys(urls) if u]

    for stage, fetch in (
        ("requests", lambda batch: _via_requests(batch, max_item_bytes)),
        ("chromium", lambda batch: _via_chromium(batch, max_item_bytes, proxy_url, stealth)),
        ("obscura", lambda batch: _via_obscura(batch, max_item_bytes, proxy_url, stealth)),
    ):
        if not pending:
            break
        try:
            got = fetch(pending)
        except Exception as e:  # noqa: BLE001
            if diagnostics is not None:
                diagnostics.append(f"image fetch via {stage} unavailable: {str(e)[:120]}")
            continue

        if got and stage != "requests" and diagnostics is not None:
            diagnostics.append(f"{len(got)} image(s) needed {stage} — the CDN refused a plain request")
        out.update(got)
        pending = [u for u in pending if u not in out]

    return out


def _via_requests(urls: list[str], cap: int) -> dict[str, Downloaded]:
    out: dict[str, Downloaded] = {}
    for url in urls:
        try:
            with requests.get(url, timeout=DOWNLOAD_TIMEOUT, stream=True) as resp:
                resp.raise_for_status()
                content = _read_capped(resp, cap)
                if content is None:
                    continue
                ctype = resp.headers.get("content-type", "application/octet-stream").split(";")[0]
        except (requests.RequestException, ValueError):
            continue
        out[url] = Downloaded(content, ctype, "requests")
    return out


def _read_capped(resp, cap: int) -> bytes | None:
    """Stream so an oversized image never fully materialises before the cap
    is enforced — the same reason the page fetch streams."""
    declared = resp.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > cap:
                return None
        except ValueError:
            pass

    chunks: list[bytes] = []
    total = 0
    for chunk in resp.iter_content(chunk_size=64 * 1024):
        total += len(chunk)
        if total > cap:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _via_chromium(urls: list[str], cap: int, proxy_url: str | None, stealth: bool) -> dict[str, Downloaded]:
    """One browser for the whole batch.

    Uses the browser's request context rather than navigating to each image:
    same TLS and headers, none of the page lifecycle.
    """
    from playwright.sync_api import sync_playwright

    out: dict[str, Downloaded] = {}
    launch: dict = {"args": ["--no-sandbox", "--disable-dev-shm-usage"]}
    if proxy_url:
        launch["proxy"] = {"server": proxy_url}

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch)
        try:
            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
                )
                if stealth
                else "Mozilla/5.0 (compatible; AgenticScrapperBot/0.1)"
            )
            for url in urls:
                try:
                    resp = context.request.get(url, timeout=BROWSER_TIMEOUT_MS)
                    if not resp.ok:
                        continue
                    body = resp.body()
                    if not body or len(body) > cap:
                        continue
                    ctype = (resp.headers.get("content-type") or "application/octet-stream").split(";")[0]
                except Exception:  # noqa: BLE001
                    continue
                out[url] = Downloaded(body, ctype, "chromium")
        finally:
            browser.close()
    return out


def _via_obscura(urls: list[str], cap: int, proxy_url: str | None, stealth: bool) -> dict[str, Downloaded]:
    """`--dump original` streams the raw body, so this is binary-safe.

    One subprocess per URL, which is why it is last: by this point the list
    is whatever two other engines could not get.
    """
    from .tier2_obscura import is_available

    if not is_available():
        return {}

    out: dict[str, Downloaded] = {}
    base = ["obscura"]
    if stealth:
        base.append("--stealth")
    if proxy_url:
        # Obscura resolves the proxy's own hostname itself and cannot reach
        # Docker's DNS, so it gets a literal IP.
        base += ["--proxy", resolve_proxy_host(proxy_url)]

    for url in urls:
        try:
            proc = subprocess.run(
                base + ["fetch", "--dump", "original", url],
                capture_output=True,
                timeout=OBSCURA_TIMEOUT,
            )
        except (subprocess.SubprocessError, OSError):
            continue
        if proc.returncode != 0 or not proc.stdout or len(proc.stdout) > cap:
            continue
        out[url] = Downloaded(proc.stdout, _sniff(proc.stdout), "obscura")
    return out


# Obscura streams the body without headers, so the type comes from the
# bytes. Only the formats an image pipeline actually accepts.
_MAGIC = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"RIFF", "image/webp"),
    (b"<svg", "image/svg+xml"),
)


def _sniff(content: bytes) -> str:
    head = content[:16]
    for magic, mime in _MAGIC:
        if head.startswith(magic):
            return mime
    return "application/octet-stream"


def encode(content: bytes) -> str:
    return base64.b64encode(content).decode("ascii")
