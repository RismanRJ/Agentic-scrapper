"""The one Celery task Go enqueues today: run a scrape job end to end.
Consumes from scrape.light (see gateway/internal/jobs/enqueue.go).

Actual page/image fetching no longer happens in this process — it's
delegated to the `runner` service (gateway/cmd/runner), which launches an
ephemeral, resource-capped, network-isolated container per job (design doc
§6). This process only talks to Postgres/MinIO/the runner's HTTP API; it
never touches the target site or the Docker socket directly.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os

import requests

from agents import metadata_map
from celery_app import app
from connector.parser import parse_connector
from db import get_conn
from storage import BUCKET, get_s3_client

RUNNER_URL = os.environ.get("RUNNER_URL", "http://runner:8090")
RUNNER_HTTP_TIMEOUT = int(os.environ.get("RUNNER_HTTP_TIMEOUT_SECONDS", "90"))


@app.task(name="tasks.run_scrape_job")
def run_scrape_job(job_id: str) -> None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE jobs SET state = 'running', started_at = now() WHERE id = %s", (job_id,))
        conn.commit()

    try:
        _run(job_id)
    except Exception as e:  # noqa: BLE001 - task boundary; must record failure, not crash the worker
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE jobs SET state = 'failed', error = %s, finished_at = now() WHERE id = %s",
                (str(e), job_id),
            )
            conn.commit()
        raise


def _run(job_id: str) -> None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.id, c.raw_skill_md, c.owner_id, c.risk_tier
            FROM jobs j JOIN connectors c ON c.id = j.connector_id
            WHERE j.id = %s
            """,
            (job_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise ValueError(f"job {job_id} or its connector no longer exists")
    connector_id, raw_skill_md, owner_id, risk_tier = row

    items, tier_reached, diagnostics, network_json = _run_sandboxed(job_id, raw_skill_md, risk_tier)

    s3 = get_s3_client()
    # §7: one blob per job. Per-image correlation (payload -> which image)
    # is the mapping agent's job in the next phase; storing the raw capture
    # now is what makes recomputing those mappings possible without
    # re-scraping.
    raw_json_ref = None
    if network_json:
        raw_json_ref = _store(
            s3,
            json.dumps(network_json).encode("utf-8"),
            "application/json",
            str(connector_id),
        )

    metadata_by_url = _mapped_metadata(connector_id, raw_skill_md, network_json)

    stored = 0
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT storage_bytes_cap FROM quotas WHERE user_id = %s", (owner_id,))
        cap_row = cur.fetchone()
        storage_cap = cap_row[0] if cap_row else None

        cur.execute("SELECT COALESCE(SUM(size_bytes), 0) FROM images WHERE owner_id = %s", (owner_id,))
        running_total = cur.fetchone()[0]

        for item in items:
            image_bytes = base64.b64decode(item["image_b64"])
            size = len(image_bytes)

            if storage_cap is not None and running_total + size > storage_cap:
                diagnostics.append(
                    f"stopped storing: owner's storage_bytes_cap ({storage_cap}) would be exceeded"
                )
                break

            storage_path = _store(s3, image_bytes, item["content_type"], str(connector_id))
            cur.execute(
                """
                INSERT INTO images (connector_id, job_id, owner_id, image_url, storage_path, size_bytes, scraped_at)
                VALUES (%s, %s, %s, %s, %s, %s, now())
                RETURNING id
                """,
                (connector_id, job_id, owner_id, item["image_url"], storage_path, size),
            )
            image_id = cur.fetchone()[0]
            # Payload-derived fields win over the DOM-scraped title: §7's
            # premise is that a site's own JSON is more stable than its markup.
            mapped = metadata_by_url.get(item["image_url"], {})
            title = mapped.get("title") or item.get("title")
            if title or raw_json_ref or mapped:
                cur.execute(
                    """
                    INSERT INTO image_metadata
                        (image_id, title, description, price, currency, tags, raw_json_ref)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        image_id,
                        title,
                        mapped.get("description"),
                        mapped.get("price"),
                        mapped.get("currency"),
                        mapped.get("tags") or [],
                        raw_json_ref,
                    ),
                )
            running_total += size
            stored += 1
        conn.commit()

    stats = json.dumps({
        "items_found": len(items),
        "items_stored": stored,
        "network_payloads_captured": len(network_json),
        "diagnostics": diagnostics,
    })
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE jobs SET state = 'succeeded', finished_at = now(), tier_reached = %s, stats = %s::jsonb
            WHERE id = %s
            """,
            (tier_reached, stats, job_id),
        )
        conn.commit()


def _mapped_metadata(connector_id, raw_skill_md: str, payloads: list[dict]) -> dict[str, dict]:
    """§7: apply the cached JMESPath mapping to captured payloads, deriving it
    once via the LLM if absent or drifted. Returns {image_url: fields}.

    Never raises: metadata is a bonus on top of the images, so a provider
    outage or a junk payload must not fail a scrape job.
    """
    if not payloads:
        return {}
    try:
        config, _ = parse_connector(raw_skill_md)
        payload = json.loads(payloads[0]["body"])

        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT json_field_mapping FROM connector_cache WHERE connector_id = %s",
                (connector_id,),
            )
            row = cur.fetchone()
            mapping = (row[0] if row else None) or {}

            rows = metadata_map.apply_mapping(payload, mapping) if mapping else []
            # Derive on first encounter, or re-derive when the site's schema
            # drifted and the cached mapping now returns mostly nulls.
            if not mapping or metadata_map.is_stale(rows):
                derived = metadata_map.derive_mapping(payload, list(config.output_schema))
                mapping = metadata_map.validate_mapping(derived, payload)
                if not mapping:
                    return {}
                cur.execute(
                    """
                    INSERT INTO connector_cache (connector_id, json_field_mapping, updated_at)
                    VALUES (%s, %s::jsonb, now())
                    ON CONFLICT (connector_id)
                    DO UPDATE SET json_field_mapping = EXCLUDED.json_field_mapping,
                                  updated_at = now()
                    """,
                    (connector_id, json.dumps(mapping)),
                )
                conn.commit()
                rows = metadata_map.apply_mapping(payload, mapping)

        # §7 correlation #1: join on the image URL shared between the payload
        # and the rendered <img src>. Positional matching is deliberately not
        # used — the doc calls it too fragile.
        return {r["image_url"]: r for r in rows if r.get("image_url")}
    except Exception as e:  # noqa: BLE001 - see docstring
        print(f"metadata mapping skipped for connector {connector_id}: {e}")
        return {}


def _run_sandboxed(job_id: str, raw_skill_md: str, risk_tier: str | None = None) -> tuple[list[dict], int, list[str], list[dict]]:
    resp = requests.post(
        f"{RUNNER_URL}/run",
        json={"job_id": job_id, "raw_skill_md": raw_skill_md, "tier": 1, "risk_tier": risk_tier},
        timeout=RUNNER_HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    result = resp.json()

    if result.get("timed_out"):
        raise RuntimeError("sandboxed scrape timed out")
    if result.get("oom_killed"):
        raise RuntimeError("sandboxed scrape was OOM-killed (memory limit exceeded)")

    stdout = result.get("stdout", "")
    try:
        payload = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
    except (json.JSONDecodeError, IndexError):
        payload = {}

    if result.get("exit_code") != 0:
        raise RuntimeError(payload.get("error") or f"sandboxed scrape failed (exit {result.get('exit_code')}): {stdout}")

    return (
        payload.get("items", []),
        payload.get("tier_reached", 1),
        list(payload.get("diagnostics", [])),
        list(payload.get("network_json", [])),
    )


def _store(s3, content: bytes, content_type: str, connector_id: str) -> str:
    digest = hashlib.sha256(content).hexdigest()
    ext = mimetypes.guess_extension(content_type) or ""
    key = f"{connector_id}/{digest}{ext}"
    s3.put_object(Bucket=BUCKET, Key=key, Body=content, ContentType=content_type)
    return key
