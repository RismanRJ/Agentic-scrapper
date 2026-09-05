"""Standalone Scrapy runner — always executed as a subprocess, never imported
into the scraping process.

Twisted's reactor is process-global and cannot be restarted once stopped, so
running Scrapy inside the same process that already ran tiers 1/2 would make
the process single-use and prone to reactor-already-installed errors. A
subprocess sidesteps that entirely and mirrors how tier 2 shells out to
Obscura.

Reads its job from JOB_SPEC_JSON (same convention as sandboxed_scrape_cli),
writes extracted items as JSON to the file named by OUTPUT_PATH. Items are
written to a file rather than stdout because Scrapy's own logging shares
stdout and would corrupt the payload.
"""

from __future__ import annotations

import json
import os
import sys

import scrapy
from scrapy.crawler import CrawlerProcess

# Runs as a script, so the package root has to be importable explicitly.
sys.path.insert(0, "/app")

from connector.parser import parse_connector  # noqa: E402
from connector.schema import PaginationType  # noqa: E402
from scrapers.extract import extract_items, find_next_page  # noqa: E402


def build_settings(rate_limit_seconds: float, max_pages: int, obey_robots: bool) -> dict:
    """Scrapy's politeness stack — the actual reason this tier exists.

    Tier 1 fires one request and gives up; this retries with backoff,
    auto-throttles against observed latency, and caps concurrency per domain.
    """
    return {
        "LOG_LEVEL": "ERROR",
        "ROBOTSTXT_OBEY": obey_robots,
        "DOWNLOAD_DELAY": rate_limit_seconds,
        "AUTOTHROTTLE_ENABLED": True,
        "AUTOTHROTTLE_START_DELAY": max(rate_limit_seconds, 0.5),
        "AUTOTHROTTLE_MAX_DELAY": 30.0,
        "AUTOTHROTTLE_TARGET_CONCURRENCY": 1.0,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 2,
        "RETRY_ENABLED": True,
        "RETRY_TIMES": 3,
        "RETRY_HTTP_CODES": [429, 500, 502, 503, 504, 522, 524, 408],
        "CLOSESPIDER_PAGECOUNT": max_pages,
        "DOWNLOAD_MAXSIZE": 10 * 1024 * 1024,  # same ceiling tiers 1/2 enforce
        "COOKIES_ENABLED": False,
        "TELNETCONSOLE_ENABLED": False,
        # HttpProxyMiddleware reads http_proxy/https_proxy from the env, so the
        # sandbox's egress proxy applies with no extra wiring.
        "USER_AGENT": "Mozilla/5.0 (compatible; AgenticScrapperBot/0.1)",
    }


def make_spider(config, fallback_body: str, collected: list):
    """A spider generated from the connector config, reusing the same
    selector extraction tiers 1 and 2 use — only the fetching differs."""

    class ConnectorSpider(scrapy.Spider):
        name = "connector"
        start_urls = [config.base_url]

        def parse(self, response):
            page_url = response.url
            for item in extract_items(response.text, config, page_url):
                collected.append({
                    "fields": item.fields,
                    "image_url": item.image_url,
                    "source_url": item.source_url,
                })

            if config.pagination.type != PaginationType.NEXT_BUTTON:
                return
            next_url = find_next_page(response.text, page_url)
            if next_url:
                yield response.follow(next_url, callback=self.parse)

    return ConnectorSpider


def main() -> int:
    spec = json.loads(os.environ["JOB_SPEC_JSON"])
    output_path = os.environ["OUTPUT_PATH"]
    config, fallback_body = parse_connector(spec["raw_skill_md"])

    rate_limit_seconds = float(spec.get("rate_limit_seconds") or 0.0)
    collected: list[dict] = []

    process = CrawlerProcess(
        settings=build_settings(
            rate_limit_seconds,
            config.pagination.max_pages,
            bool(spec.get("obey_robots", True)),
        )
    )
    process.crawl(make_spider(config, fallback_body, collected))
    process.start()  # blocks until the crawl finishes

    with open(output_path, "w") as f:
        json.dump(collected, f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
