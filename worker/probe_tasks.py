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
from urllib.parse import urlparse

import requests

from agents import connector_gen
from celery_app import app
from connector.parser import parse_connector
from db import get_conn
from scrapers.extract import extract_items

RUNNER_URL = os.environ.get("RUNNER_URL", "http://runner:8090")
RUNNER_HTTP_TIMEOUT = int(os.environ.get("RUNNER_HTTP_TIMEOUT_SECONDS", "90"))
SAMPLE_SIZE = 6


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
        skill_md, samples = _probe(url, description)
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE connector_probes
                SET status='succeeded', proposed_skill_md=%s, sample_items=%s::jsonb,
                    finished_at=now()
                WHERE id=%s
                """,
                (skill_md, json.dumps(samples), probe_id),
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


def _probe(url: str, description: str) -> tuple[str, list[dict]]:
    html = _fetch_in_sandbox(url)
    if not html.strip():
        raise ValueError("the page returned no HTML to work with")

    proposal = connector_gen.propose(html, url, description)
    validated, warnings = connector_gen.validate_proposal(proposal, html)
    if not validated:
        raise ValueError("could not derive working selectors: " + "; ".join(warnings))

    # A record's picture usually lives on a CDN, not on the page's own
    # domain, so without this the connector scrapes names and prices and no
    # images at all. Derived from the page, declared in the skill.md, and
    # still subject to admin approval before it opens any egress.
    skill_md = connector_gen.render_skill_md(
        validated, url, extra_domains=connector_gen.asset_domains(html, validated, url)
    )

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
    return skill_md, samples


def _fetch_in_sandbox(url: str) -> str:
    """Reuse the runner's ephemeral container. A throwaway connector whose
    only job is to hand back the page: `html` is a special item selector the
    sandboxed CLI understands as "return the raw page"."""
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
    return html


def _probe_job_id() -> str:
    import uuid

    return str(uuid.uuid4())
