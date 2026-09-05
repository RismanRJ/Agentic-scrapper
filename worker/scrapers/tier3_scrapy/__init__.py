"""Tier 3 of the escalation ladder (design doc §3): Scrapy.

What this tier actually adds over tier 1 is Scrapy's politeness and
resilience stack — retry with backoff on 429/5xx, AUTOTHROTTLE against
observed latency, per-domain concurrency caps, and robots.txt handling.
So its useful escalation trigger is a *transient* failure (rate limiting,
flaky 5xx) rather than a rendering gap: tier 2 already covers JS, and
Scrapy has no JS engine, so it can't rescue a page tier 2 couldn't render.

Runs the crawl in a subprocess (spider_runner.py) because Twisted's
reactor is process-global and non-restartable — the same reason the design
doc called for a separate worker pool. Isolating it to a subprocess solves
that constraint without a second Celery deployment.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

from connector.schema import ConnectorConfig

from ..ladder import ScrapedItem
from ..tier1_requests import _min_interval_seconds

RUNNER = os.path.join(os.path.dirname(__file__), "spider_runner.py")
# A crawl legitimately takes longer than a single fetch — several pages,
# throttled, with retries.
CRAWL_TIMEOUT_SECONDS = 300


def fetch(
    config: ConnectorConfig,
    fallback_body: str,
    *,
    raw_skill_md: str | None = None,
    obey_robots: bool = True,
) -> list[ScrapedItem]:
    if not raw_skill_md:
        # The subprocess re-parses the connector rather than receiving a
        # pickled config object; without the source there's nothing to run.
        raise NotImplementedError("tier 3 requires raw_skill_md to run the spider")

    spec = {
        "raw_skill_md": raw_skill_md,
        "rate_limit_seconds": _min_interval_seconds(config.rate_limit),
        "obey_robots": obey_robots,
    }

    with tempfile.TemporaryDirectory() as tmp:
        out_path = os.path.join(tmp, "items.json")
        proc = subprocess.run(
            [sys.executable, RUNNER],
            capture_output=True,
            timeout=CRAWL_TIMEOUT_SECONDS,
            check=False,
            env={**os.environ, "JOB_SPEC_JSON": json.dumps(spec), "OUTPUT_PATH": out_path},
        )
        if proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"scrapy crawl failed: {stderr[:500]}")

        if not os.path.exists(out_path):
            return []
        with open(out_path) as f:
            raw_items = json.load(f)

    return [
        ScrapedItem(
            fields=i.get("fields") or {},
            image_url=i.get("image_url"),
            source_url=i.get("source_url"),
        )
        for i in raw_items
    ]
