"""Escalation ladder driver (design doc §3). Each tier is a callable
`(config, fallback_body) -> list[ScrapedItem]`; tiers 1 and 2 are real (see
tier1_requests.py, tier2_obscura.py), tiers 3-4 are registered stubs that
raise NotImplementedError until their phases land. Tier functions are
injected rather than imported here so the driver's escalation logic stays
independently testable without any real tier existing (see
tests/test_ladder.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from connector.schema import ConnectorConfig


@dataclass
class ScrapedItem:
    """One scraped record: whatever fields the connector declared, plus an
    optional image.

    Images are no longer required. A connector can scrape articles, prices,
    reviews or listings that have no image at all — `fields` holds whatever
    its selectors named, and image handling is one optional branch rather
    than the point of the system.
    """

    fields: dict = field(default_factory=dict)
    image_url: str | None = None
    source_url: str | None = None

    @property
    def title(self) -> str | None:
        """Convenience for the common case; `title` is just a declared field."""
        return self.fields.get("title")


@dataclass
class ScrapeResult:
    items: list[ScrapedItem]
    tier_reached: int
    diagnostics: list[str] = field(default_factory=list)


TierFn = Callable[[ConnectorConfig, str], list[ScrapedItem]]


def _tier3_unavailable(config: ConnectorConfig, fallback_body: str) -> list[ScrapedItem]:
    raise NotImplementedError("tier 3 (Scrapy) not wired in")


def _tier4_stub(config: ConnectorConfig, fallback_body: str) -> list[ScrapedItem]:
    raise NotImplementedError("tier 4 (browser-use) not yet implemented")


def _needs_escalation(items: list[ScrapedItem]) -> bool:
    # Zero items is the one unambiguous signal available without a
    # per-connector expected-count baseline. §3's "far below what the
    # selector implies" needs such a baseline (not yet defined anywhere in
    # the schema) — narrower than the doc's language on purpose, rather
    # than guessing a threshold.
    return len(items) == 0


def run_ladder(
    config: ConnectorConfig,
    fallback_body: str,
    tier1_fn: TierFn,
    tier2_fn: TierFn | None = None,
    tier3_fn: TierFn | None = None,
) -> ScrapeResult:
    def _tier2_unavailable(config: ConnectorConfig, fallback_body: str) -> list[ScrapedItem]:
        raise NotImplementedError("tier 2 (Obscura) not wired in")

    tiers: list[tuple[int, TierFn]] = [
        (1, tier1_fn),
        (2, tier2_fn or _tier2_unavailable),
        (3, tier3_fn or _tier3_unavailable),
        (4, _tier4_stub),
    ]

    diagnostics: list[str] = []
    last_error: Exception | None = None
    last_tier = tiers[0][0]
    for tier_num, tier_fn in tiers:
        last_tier = tier_num
        try:
            items = tier_fn(config, fallback_body)
        except NotImplementedError as e:
            diagnostics.append(f"tier {tier_num} unavailable: {e}")
            continue
        except Exception as e:  # noqa: BLE001
            # A tier that fails is a tier that did not work, which is the
            # entire premise of having more than one. Letting the exception
            # out kills the job at tier 1 for exactly the pages the higher
            # tiers exist to handle: a site that answers a plain request
            # with 403 and renders fine in a browser engine ends the run
            # before that engine is ever tried.
            #
            # The last tier's failure still surfaces, because by then there
            # is nothing left to escalate to.
            diagnostics.append(f"tier {tier_num} failed: {str(e)[:200]}")
            last_error = e
            continue

        if not _needs_escalation(items):
            return ScrapeResult(items=items, tier_reached=tier_num, diagnostics=diagnostics)

        diagnostics.append(f"tier {tier_num} returned 0 items, escalating")

    # Nothing worked. If a tier failed outright, that is the reason and it
    # is worth more than "0 items" — an empty result with no explanation is
    # the hardest kind of failure to act on.
    if last_error is not None:
        raise last_error

    return ScrapeResult(items=[], tier_reached=last_tier, diagnostics=diagnostics)
