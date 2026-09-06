"""Connector editor scoping (§2a), consumed from scrape.light.

Takes the owner's plain-language change request plus the connector's
current config, and answers with the settings it maps onto and the things
this platform cannot do. The answer drives a form, so everything in it is
validated against the capability catalogue first — see agents/capabilities.
"""

from __future__ import annotations

import json

from agents import capabilities
from celery_app import app
from connector.parser import parse_connector
from db import get_conn


@app.task(name="tasks.scope_connector")
def scope_connector(connector_id: str) -> None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.scope_request, c.raw_skill_md, c.run_every_minutes,
                   c.retention_days, c.notify_on_finish, c.api_sample,
                   p.min_interval_minutes, p.max_retention_days, p.name
            FROM connectors c
            JOIN users u ON u.id = c.owner_id
            JOIN plans p ON p.code = u.plan_code
            WHERE c.id = %s
            """,
            (connector_id,),
        )
        row = cur.fetchone()
    if row is None:
        return
    (request, raw_skill_md, run_every, retention, notify,
     api_sample, min_interval, max_retention, plan_name) = row
    if not request:
        return

    try:
        result = capabilities.scope(
            request,
            _current_settings(raw_skill_md, run_every, retention, notify),
            min_interval_minutes=min_interval,
            max_retention_days=max_retention,
            plan_name=plan_name,
            # What the page's own API returns. Without this the honest
            # answer to "also capture the category" is "the platform cannot
            # infer categories" — true of the markup, false of the page.
            api_fields=capabilities.api_field_names(api_sample or []),
        )
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE connectors SET scope_status='ready', scope_result=%s::jsonb, "
                "scope_error=NULL WHERE id=%s",
                (json.dumps(result), connector_id),
            )
            conn.commit()
    except Exception as e:  # noqa: BLE001 - the editor must see why, not hang on 'running'
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE connectors SET scope_status='failed', scope_error=%s WHERE id=%s",
                (str(e)[:1000], connector_id),
            )
            conn.commit()
        raise


def _current_settings(raw_skill_md: str, run_every_minutes: int, retention: int, notify: bool) -> dict:
    """What the connector is set to now, in the catalogue's own terms.

    Given to the model so it proposes changes rather than restating the
    config, and so "scrape one more page" resolves against a real number.
    """
    settings = {
        "run_every_minutes": run_every_minutes,
        "retention_days": retention,
        "notify_on_finish": notify,
    }
    try:
        config, _ = parse_connector(raw_skill_md)
    except Exception:  # noqa: BLE001 - a draft mid-edit may not parse yet
        return settings

    settings.update({
        "max_pages": config.pagination.max_pages,
        "pagination_type": config.pagination.type.value,
        "rate_limit": config.rate_limit,
        "fields": {k: v for k, v in config.selectors.items() if k != "item"},
        "extra_domains": list(config.extra_domains),
    })
    return settings
