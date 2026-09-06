"""Is this connector still working?

A site reshuffles its markup, the selectors match nothing, and the job
still reports success — because finding zero products is not an error, it
is a valid answer to "what is on this page". The customer discovers it
when their board is empty, and in this category that is the single most
common reason people stop paying.

So a run is judged against this connector's own history rather than
against any absolute number. Twelve products is healthy for a curated
drops page and catastrophic for a 500-item catalogue, and only the
connector's own past can tell the difference.
"""

from __future__ import annotations

import statistics

# Runs to compare against. Enough to survive one bad day without letting a
# gradual decline set the new normal.
HISTORY_RUNS = 10
# Never judge on fewer than this: two runs is not a baseline, and calling a
# connector broken on its second run is how you teach people to ignore it.
MIN_HISTORY = 3

BROKEN_RATIO = 0.25
DEGRADED_RATIO = 0.6


def assess(count: int, history: list[int]) -> tuple[str, str]:
    """Return (health, detail) for a run that found `count` items."""
    usable = [n for n in history if n > 0][:HISTORY_RUNS]

    if count == 0:
        # Zero is unambiguous whether or not there is history: a listing
        # that renders nothing is broken, or the site has stopped listing.
        return "broken", "this run found nothing"

    if len(usable) < MIN_HISTORY:
        return "ok", f"{count} items ({len(usable)} earlier run(s) to compare against)"

    baseline = statistics.median(usable)
    ratio = count / baseline

    if ratio <= BROKEN_RATIO:
        return "broken", (
            f"found {count} items, usually about {baseline:.0f} — "
            "the page's markup has probably changed"
        )
    if ratio <= DEGRADED_RATIO:
        return "degraded", (
            f"found {count} items, usually about {baseline:.0f}"
        )
    return "ok", f"{count} items (usually about {baseline:.0f})"
