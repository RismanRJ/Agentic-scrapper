"""Connector-builder probe (§2a), consumed from scrape.light.

Fetches the target page through the SAME sandboxed runner a real scrape
uses — a user-supplied URL is exactly the untrusted input the sandbox
exists for, so probing must not get a shortcut around it.

Flow: fetch page in sandbox -> LLM proposes selectors -> validate the
proposal against that same page -> extract a few real records as the
preview the user confirms.
"""

from __future__ import annotations

import json
import os
import time
from urllib.parse import urlparse

import requests

from agents import connector_gen
from scrapers import blocked as blocked_page
from scrapers import structured
from celery_app import app
from connector.parser import parse_connector
from db import get_conn
from scrapers.extract import extract_items

RUNNER_URL = os.environ.get("RUNNER_URL", "http://runner:8090")
RUNNER_HTTP_TIMEOUT = int(os.environ.get("RUNNER_HTTP_TIMEOUT_SECONDS", "90"))
SAMPLE_SIZE = 6
# Below this, a page's JSON-LD is probably describing one product or a
# breadcrumb rather than a listing, and selectors will do better.
MIN_STRUCTURED_RECORDS = 3
# One orchestrator allowlist tick (30s) plus room for squid to reload.
ALLOWLIST_SYNC_WAIT_SECONDS = int(os.environ.get("ALLOWLIST_SYNC_WAIT_SECONDS", "40"))


@app.task(name="tasks.probe_connector")
def probe_connector(probe_id: str) -> None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE connector_probes SET status='running' WHERE id=%s RETURNING url, description",
            (probe_id,),
        )
        row = cur.fetchone()
        conn.commit()
    if row is None:
        return
    url, description = row

    try:
        skill_md, samples, api_sample = _probe(probe_id, url, description)
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE connector_probes
                SET status='succeeded', proposed_skill_md=%s, sample_items=%s::jsonb,
                    api_sample=%s::jsonb, finished_at=now()
                WHERE id=%s
                """,
                (skill_md, json.dumps(samples), json.dumps(api_sample), probe_id),
            )
            conn.commit()
    except Exception as e:  # noqa: BLE001 - surface the reason to the user, don't crash the worker
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE connector_probes SET status='failed', error=%s, finished_at=now() WHERE id=%s",
                (str(e)[:1000], probe_id),
            )
            conn.commit()
        raise


def _probe(probe_id: str, url: str, description: str) -> tuple[str, list[dict], list[dict]]:
    html, blocked, payloads = _fetch_in_sandbox(url)
    if not html.strip():
        raise ValueError("the page returned no HTML to work with")

    # Said before anything else, because everything after this would blame
    # the wrong thing. A user told "could not derive working selectors" on
    # a bot wall will rewrite their description, try other phrasings, and
    # conclude the product is broken — when the site simply turned us away.
    wall = blocked_page.detect(html)
    if wall:
        raise ValueError(
            f"{wall}. Nothing can be extracted from a page we were not "
            "allowed to load; this site needs a different approach, not a "
            "different description."
        )

    try:
        return _derive(html, url, description, granted=[], payloads=payloads)
    except ValueError:
        # A client-rendered listing fetches its records from an API on
        # another host. Blocked, the page still renders its chrome and its
        # own empty state, so nothing here is missing except the records —
        # and no inspection of the markup distinguishes that from a page
        # that genuinely has none. Failing to derive selectors while the
        # page was denied data is the signal. Open what it asked for and
        # try once more; the retry is also what proves those hosts earned
        # their place in the connector.
        if not blocked:
            raise
        granted = _grant_probe_domains(probe_id, blocked)
        if not granted:
            raise
        html, _, payloads = _fetch_in_sandbox(url)
        return _derive(html, url, description, granted, payloads)


def _derive(
    html: str, url: str, description: str, granted: list[str],
    payloads: list[dict] | None = None,
) -> tuple[str, list[dict]]:
    # If the page publishes schema.org data about its products, take it.
    # It describes what the page means rather than how it looks, so it
    # survives redesigns that break every selector — and it lists products
    # a lazy-loaded grid has not rendered into the markup at all, which is
    # otherwise a page nothing can read.
    records = structured.extract(html)
    if len(records) >= MIN_STRUCTURED_RECORDS:
        skill_md = connector_gen.render_structured_skill_md(
            url, records, extra_domains=granted
        )
        samples = [
            {"fields": {k: v for k, v in r.items() if k != "image"},
             "image_url": r.get("image")}
            for r in records[:SAMPLE_SIZE]
        ]
        return skill_md, samples, (payloads or [])

    proposal = connector_gen.propose(html, url, description)
    validated, warnings = connector_gen.validate_proposal(proposal, html)
    if not validated:
        raise ValueError("could not derive working selectors: " + "; ".join(warnings))

    # Both kinds of off-domain host a record needs: the CDN its picture
    # comes from, and any API the page had to reach to have records at all.
    # Without these the connector scrapes names and prices and no images.
    # Derived from the page, declared in the skill.md, and still subject to
    # admin approval before any of it opens egress for a real scrape.
    extra = connector_gen.asset_domains(html, validated, url)
    extra += [d for d in granted if d not in extra]
    skill_md = connector_gen.render_skill_md(validated, url, extra_domains=extra)

    # Extract with the generated connector so the preview is real records
    # produced by the actual pipeline, not the model's description of them.
    config, fallback = parse_connector(skill_md)
    items = extract_items(html, config, url)
    samples = [
        {"fields": i.fields, "image_url": i.image_url}
        for i in items[:SAMPLE_SIZE]
    ]
    if not samples:
        raise ValueError("generated selectors extracted no records from the page")
    return skill_md, samples, (payloads or [])


def _fetch_in_sandbox(url: str) -> tuple[str, list[str], list[dict]]:
    """Reuse the runner's ephemeral container. A throwaway connector whose
    only job is to hand back the page: `html` is a special item selector the
    sandboxed CLI understands as "return the raw page".

    Returns the page plus the hosts whose data requests the egress proxy
    refused, which is what makes a second, wider probe possible.
    """
    parsed = urlparse(url)
    probe_skill_md = (
        "---\n"
        "name: probe\n"
        f'base_url: "{url}"\n'
        "auth: none\n"
        'rate_limit: "1 req / 1s"\n'
        "pagination:\n"
        "  type: none\n"
        "  max_pages: 1\n"
        "selectors:\n"
        '  item: "html"\n'
        "output_schema:\n"
        "  - raw_html\n"
        "allowed_actions: [read, extract]\n"
        "---\n"
    )
    resp = requests.post(
        f"{RUNNER_URL}/run",
        json={
            "job_id": _probe_job_id(),
            "raw_skill_md": probe_skill_md,
            "tier": 1,
            "risk_tier": "green",
            "return_raw_html": True,
        },
        timeout=RUNNER_HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    result = resp.json()
    if result.get("timed_out"):
        raise RuntimeError(f"probe timed out fetching {parsed.netloc}")

    stdout = (result.get("stdout") or "").strip()
    payload = json.loads(stdout.splitlines()[-1]) if stdout else {}
    if result.get("exit_code") != 0:
        raise RuntimeError(payload.get("error") or f"probe failed fetching {parsed.netloc}")

    html = payload.get("raw_html") or ""
    if not html:
        raise RuntimeError("probe returned no page content")
    return html, list(payload.get("candidate_domains") or []), list(payload.get("network_json") or [])


def _grant_probe_domains(probe_id: str, domains: list[str]) -> list[str]:
    """Open the hosts this probe's page asked for, for this probe's TTL.

    Written as probe rows so they expire on the same clock as the probe's
    own grant and appear in the same place a reviewer already looks. This
    is still scoped to the sandbox: squid refuses every private, loopback
    and link-local destination regardless of what is on this list.
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT owner_id, url FROM connector_probes WHERE id=%s", (probe_id,)
        )
        row = cur.fetchone()
        if row is None:
            return []
        owner_id, probe_url = row
        for domain in domains:
            cur.execute(
                """
                INSERT INTO connector_probes (owner_id, url, domain, description, status)
                VALUES (%s, %s, %s, %s, 'succeeded')
                """,
                (owner_id, probe_url, domain, f"data host for {probe_url}"),
            )
        conn.commit()

    # ponytail: waits for the orchestrator's allowlist tick rather than
    # asking it to sync now. A probe already takes minutes; add an explicit
    # sync endpoint if that stops being true.
    time.sleep(ALLOWLIST_SYNC_WAIT_SECONDS)
    return domains


def _probe_job_id() -> str:
    import uuid

    return str(uuid.uuid4())
