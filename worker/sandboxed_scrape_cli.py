"""Entry point for the ephemeral, per-job sandboxed container (design doc
§6). Launched by the Go `runner` service via `docker run`, attached only to
the `sandbox` network (no route to postgres/redis/minio — total network
segregation, not just internet-blocking) with HTTP(S)_PROXY pointed at
egress-proxy, so this is the only place actual page/image fetches happen.

Reads its job spec from the JOB_SPEC_JSON env var (not a CLI arg — argv
would show up in `docker inspect`/`ps` for other processes on the host, and
a mounted file needs a docker-out-of-docker volume-mount path that's more
plumbing than an env var for no real benefit here). Writes exactly one JSON
object to stdout: the runner treats that as the whole result, and exit code
as the success/failure signal. Never writes to Postgres or MinIO directly —
the Celery worker (which has those credentials) does that after collecting
this process's output.
"""

from __future__ import annotations

import base64
import json
import os
import sys

import requests

from connector.parser import parse_connector
from scrapers import tier2, tier2_obscura, tier3_scrapy
from scrapers.ladder import run_ladder
from scrapers.tier1_requests import fetch as tier1_fetch

DOWNLOAD_TIMEOUT = 15
MAX_TOTAL_IMAGE_BYTES = 20 * 1024 * 1024  # keep the runner's captured stdout bounded
MAX_ITEM_BYTES = 8 * 1024 * 1024  # per-image cap — see _download()


def main() -> int:
    raw_spec = os.environ.get("JOB_SPEC_JSON")
    if not raw_spec:
        print(json.dumps({"error": "JOB_SPEC_JSON is not set"}))
        return 1

    try:
        spec = json.loads(raw_spec)
        # The ladder escalates internally (tier 1 -> 2 -> ...); this field is
        # the *starting* tier, and starting anywhere but 1 isn't supported.
        tier = spec.get("tier", 1)
        if tier != 1:
            raise ValueError(f"sandboxed_scrape_cli only supports starting at tier 1, got {tier}")

        # Stealth is gated on the connector's admin-assigned risk tier
        # (§6a): the ladder must never silently escalate a connector into
        # evasion. Anything that isn't explicitly red runs without it.
        stealth = spec.get("risk_tier") == "red"
        # Images are ~95% of the bytes a scrape moves. When they are not
        # wanted, the saving is not just storage: the browser is told not
        # to request them either, so the run is faster and cheaper on
        # bandwidth as well.
        capture_images = spec.get("capture_images", True)
        # Route the engine's traffic through the same egress allowlist
        # everything else in the sandbox uses.
        proxy_url = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY")

        config, fallback_body = parse_connector(spec["raw_skill_md"])

        # Connector-builder probe (§2a): hand back the rendered page instead
        # of extracting records — there are no selectors yet, deriving them
        # is the whole point. Runs through the identical sandbox: a
        # user-supplied URL is exactly the untrusted input it exists for.
        if spec.get("return_raw_html"):
            blocked: set[str] = set()
            payloads: list[dict] = []
            html = _probe_html(config, fallback_body, proxy_url, stealth, blocked, payloads)
            print(json.dumps({
                "raw_html": html,
                "tier_reached": 1,
                "diagnostics": [],
                "items": [],
                # Hosts the page needed data from and could not reach. The
                # builder re-probes with these opened, so a client-rendered
                # listing yields products instead of its own empty state.
                "candidate_domains": _content_hosts(blocked, config.base_url),
                # §7: the JSON the page fetched for itself. A listing API
                # carries fields the rendered markup never shows, so a
                # request the DOM cannot satisfy can often be satisfied here.
                "network_json": payloads,
            }))
            return 0

        # Filled during the render itself when chromium runs — no second
        # request, and it sees POST endpoints and anything needing the
        # page's own session, which replaying a URL cannot.
        captured: list[dict] = []

        result = run_ladder(
            config,
            fallback_body,
            tier1_fn=tier1_fetch,
            tier2_fn=lambda c, b: tier2.fetch(
                c, b, proxy_url=proxy_url, stealth=stealth,
                json_payloads=captured, load_images=capture_images,
            ),
            tier3_fn=lambda c, b: tier3_scrapy.fetch(c, b, raw_skill_md=spec["raw_skill_md"]),
        )

        items_out = []
        total_bytes = 0
        diagnostics = list(result.diagnostics)
        for item in result.items:
            record = {
                "fields": item.fields,
                "source_url": item.source_url,
                "image_url": item.image_url,
                "image_b64": None,
                "content_type": None,
            }

            # An image is one optional facet of a record. A record with no
            # image, or whose image fails to download, is still kept — its
            # fields are the point.
            if item.image_url and capture_images:
                if total_bytes >= MAX_TOTAL_IMAGE_BYTES:
                    diagnostics.append("stopped downloading images: MAX_TOTAL_IMAGE_BYTES reached")
                else:
                    image_b64, content_type, size = _download(item.image_url)
                    if image_b64 is None:
                        diagnostics.append(f"image download failed (record kept): {item.image_url}")
                    else:
                        total_bytes += size
                        record["image_b64"] = image_b64
                        record["content_type"] = content_type

            items_out.append(record)

        # §7. Chromium captures real response bodies as it renders, so when
        # it ran there is nothing left to do. Obscura cannot read bodies at
        # all — it only reports request URLs — so for pages it rendered, the
        # endpoints get replayed instead. Best-effort either way: the items
        # are already extracted, and losing a finished scrape to a
        # nice-to-have would be a bad trade.
        network_json = captured
        if not network_json and result.tier_reached >= 2:
            try:
                network_json = tier2_obscura.capture_network_json(
                    config.base_url, proxy_url=proxy_url, stealth=stealth
                )
            except Exception as e:  # noqa: BLE001
                diagnostics.append(f"network JSON capture skipped: {str(e)[:160]}")

        print(json.dumps({
            "items": items_out,
            "tier_reached": result.tier_reached,
            "diagnostics": diagnostics,
            "network_json": network_json,
        }))
        return 0
    except Exception as e:  # noqa: BLE001 - must always emit valid JSON, never a bare traceback
        print(json.dumps({"error": str(e)}))
        return 1


# Hosts that never carry the records a connector is for. Opening egress to
# an analytics or ads endpoint buys nothing and widens the sandbox, so they
# are dropped before anyone is asked to approve them.
TRACKER_FRAGMENTS = (
    "google-analytics", "googletagmanager", "googlesyndication", "doubleclick",
    "google.com", "gstatic.com", "facebook.", "facebook.net", "clevertap",
    "firebase", "firebaseinstallations", "segment.", "hotjar", "sentry",
    "newrelic", "mixpanel", "amplitude", "branch.io", "appsflyer", "criteo",
    "bing.com", "clarity.ms", "tiktok", "snapchat", "pinterest",
)
MAX_CANDIDATE_DOMAINS = 5


def _content_hosts(hosts: set[str], base_url: str) -> list[str]:
    """Blocked data hosts that plausibly serve content, not telemetry."""
    from urllib.parse import urlparse

    page_host = urlparse(base_url).hostname or ""
    out = [
        h for h in sorted(hosts)
        if h != page_host and not any(f in h for f in TRACKER_FRAGMENTS)
    ]
    return out[:MAX_CANDIDATE_DOMAINS]


def _probe_html(
    config,
    fallback_body: str,
    proxy_url: str | None,
    stealth: bool,
    blocked_hosts: set[str] | None = None,
    json_payloads: list[dict] | None = None,
) -> str:
    """Fetch a page for the connector builder, rendered.

    A scrape escalates tier 1 -> tier 2 to avoid paying for a browser it
    may not need. A probe runs once and everything downstream depends on
    seeing what a visitor sees, so it renders up front.

    It used to guess, escalating only when the raw HTML looked "too short
    to be real". That threshold is unguessable: a listing whose data was
    refused returns a couple hundred characters of chrome around an empty
    state and reads as a perfectly normal page, so the browser never ran,
    nothing recorded which host the page had been denied, and the model was
    handed a shell with no records in it.
    """
    from scrapers import tier1_requests, tier2, tier2_obscura, tier2_playwright

    # Chromium first, because it is the only engine that reports which hosts
    # a page was denied and captures the JSON the page fetched — both of
    # which the builder needs and neither of which obscura can give.
    #
    # But "first" is not "only". The engines fail differently on the same
    # URL: obscura renders pages chromium is refused outright, because a
    # bespoke engine does not carry headless Chrome's tells. Preferring
    # chromium unconditionally is what made a site that obscura reads
    # perfectly report "could not derive working selectors".
    if tier2_playwright.is_available():
        try:
            html = tier2_playwright.render(
                config.base_url,
                proxy_url=proxy_url,
                stealth=stealth,
                blocked_hosts=blocked_hosts,
                json_payloads=json_payloads,
            )
            if tier2.unusable(html) is None:
                return html
        except Exception:
            pass

    if tier2_obscura.is_available():
        try:
            html = tier2_obscura._render(config.base_url, proxy_url=proxy_url, stealth=stealth)
            if tier2.unusable(html) is None:
                return html
        except Exception:
            pass

    # Nothing produced a usable page. Return chromium's attempt if we have
    # one so the caller can say *why* — a bot wall explains itself, and
    # swallowing it in favour of a plain fetch loses that.
    try:
        return tier2.render(
            config.base_url, proxy_url=proxy_url, stealth=stealth,
            blocked_hosts=blocked_hosts, json_payloads=json_payloads,
        )
    except Exception:
        return tier1_requests._get_page(config.base_url)


def _download(url: str) -> tuple[str | None, str, int]:
    """Streams the response so a single oversized image can never fully
    materialize in memory before MAX_ITEM_BYTES is enforced — the batch-level
    MAX_TOTAL_IMAGE_BYTES check in main() only runs *between* items, so
    without this a single huge image would already be loaded (and could OOM
    the container) before that check ever got a chance to run.
    """
    try:
        with requests.get(url, timeout=DOWNLOAD_TIMEOUT, stream=True) as resp:
            resp.raise_for_status()
            content_length = resp.headers.get("content-length")
            if content_length is not None and int(content_length) > MAX_ITEM_BYTES:
                return None, "", 0

            content_type = resp.headers.get("content-type", "application/octet-stream").split(";")[0]
            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                total += len(chunk)
                if total > MAX_ITEM_BYTES:
                    return None, "", 0  # abort mid-stream; discard partial data
                chunks.append(chunk)
            content = b"".join(chunks)
    except (requests.RequestException, ValueError):
        return None, "", 0
    return base64.b64encode(content).decode("ascii"), content_type, len(content)


if __name__ == "__main__":
    sys.exit(main())
