"""Recording what a run saw, and what changed since the last one.

This is the part that makes repeat runs worth anything. Dedupe still stops
the same product being *stored* twice — an image already held is not worth
holding again — but the observation is recorded every time regardless, so
the second run of a catalogue is no longer a wasted one.

Changes are computed here, once, when the run lands. Deriving them later
from a moving window would let the same price drop appear and disappear
depending on when someone looked, and "did my competitor cut prices on
Tuesday" has to have one answer.
"""

from __future__ import annotations

from .identity import in_stock, parse_price, product_key

# Below this, a "price change" is rounding, a currency conversion wobble, or
# a site A/B testing its own formatting. Reporting those trains people to
# ignore the alerts that matter.
MIN_PRICE_DELTA = 1.0


def record(cur, connector_id, owner_id, job_id, items: list[dict]) -> list[dict]:
    """Write one observation per item and return the changes since last run.

    `items` are the raw scraped records, before dedupe: what was on the
    page is what was observed, whether or not we chose to store its image.
    """
    previous = _previous_observations(cur, connector_id)
    seen: set[str] = set()
    changes: list[dict] = []

    for rank, item in enumerate(items, start=1):
        fields = item.get("fields") or {}
        key = product_key(fields, item.get("image_url"), item.get("source_url"))
        if not key:
            # No stable identity: record nothing rather than compare this
            # against whatever happened to be in the same position.
            continue
        if key in seen:
            continue
        seen.add(key)

        title = fields.get("title") or fields.get("name")
        price_raw = fields.get("price") or fields.get("mrp")
        price, currency = parse_price(price_raw)
        stock = in_stock(fields)

        cur.execute(
            """
            INSERT INTO observations (connector_id, owner_id, job_id, product_key,
                                      title, price, price_raw, currency, in_stock,
                                      rank, source_url, fields)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            """,
            (connector_id, owner_id, job_id, key, title, price, price_raw,
             currency, stock, rank, item.get("source_url"), _json(fields)),
        )

        change = _diff(previous.get(key), key, title, price, currency, stock)
        if change:
            changes.append(change)

    changes.extend(_disappeared(previous, seen))

    for change in changes:
        cur.execute(
            """
            INSERT INTO changes (connector_id, owner_id, job_id, product_key, kind,
                                 title, old_price, new_price, currency)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (connector_id, owner_id, job_id, change["product_key"], change["kind"],
             change.get("title"), change.get("old_price"), change.get("new_price"),
             change.get("currency")),
        )

    return changes


def _previous_observations(cur, connector_id) -> dict[str, dict]:
    """The most recent observation of each product for this connector.

    DISTINCT ON rather than a window function: it is the same answer, it is
    the query Postgres optimises for the index this table has, and it reads
    as what it does.
    """
    cur.execute(
        """
        SELECT DISTINCT ON (product_key)
               product_key, title, price, currency, in_stock, observed_at
        FROM observations
        WHERE connector_id = %s
        ORDER BY product_key, observed_at DESC
        """,
        (connector_id,),
    )
    return {
        row[0]: {
            "title": row[1],
            "price": float(row[2]) if row[2] is not None else None,
            "currency": row[3],
            "in_stock": row[4],
        }
        for row in cur.fetchall()
    }


def _diff(prior, key, title, price, currency, stock) -> dict | None:
    if prior is None:
        return {"product_key": key, "kind": "new", "title": title,
                "new_price": price, "currency": currency}

    if prior.get("in_stock") is False and stock is not False:
        return {"product_key": key, "kind": "back_in_stock", "title": title,
                "new_price": price, "currency": currency}

    old = prior.get("price")
    # A comparison needs two numbers. One missing price means the parse
    # failed or the page changed shape, and neither is a price change.
    if old is None or price is None:
        return None
    if abs(price - old) < MIN_PRICE_DELTA:
        return None

    return {
        "product_key": key,
        "kind": "price_drop" if price < old else "price_rise",
        "title": title,
        "old_price": old,
        "new_price": price,
        "currency": currency,
    }


# A run that comes back with a fraction of what it used to see has more
# likely broken than watched a catalogue empty out. Below this ratio,
# absence is not treated as evidence of anything.
MIN_COVERAGE_FOR_GONE = 0.6


def _disappeared(previous: dict[str, dict], seen: set[str]) -> list[dict]:
    """Products that were there last time and are not now.

    Reported as 'gone' rather than 'sold out': a listing can vanish because
    it sold out, because it was delisted, or because it moved to page two.
    The honest claim is that it is no longer where we were looking.

    Suppressed entirely when a run returns far less than it used to. A
    connector whose selectors broke returns five products instead of fifty,
    and reporting the other forty-five as gone would bury the one alert
    that matters — the broken connector — under forty-five that are wrong.
    """
    if not previous:
        return []
    if len(seen) < len(previous) * MIN_COVERAGE_FOR_GONE:
        return []

    return [
        {
            "product_key": key,
            "kind": "gone",
            "title": prior.get("title"),
            "old_price": prior.get("price"),
            "currency": prior.get("currency"),
        }
        for key, prior in previous.items()
        if key not in seen
    ]


def _json(value) -> str:
    import json

    return json.dumps(value)
