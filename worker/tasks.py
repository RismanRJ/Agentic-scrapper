"""The one Celery task Go enqueues today: run a scrape job end to end.
Consumes from scrape.light (see gateway/internal/jobs/enqueue.go)."""

from __future__ import annotations

import hashlib
import json
import mimetypes

import requests

from celery_app import app
from connector.parser import parse_connector
from db import get_conn
from scrapers.ladder import run_ladder
from scrapers.tier1_requests import fetch as tier1_fetch
from storage import BUCKET, get_s3_client

DOWNLOAD_TIMEOUT = 15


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
            SELECT c.id, c.raw_skill_md, c.owner_id
            FROM jobs j JOIN connectors c ON c.id = j.connector_id
            WHERE j.id = %s
            """,
            (job_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise ValueError(f"job {job_id} or its connector no longer exists")
    connector_id, raw_skill_md, owner_id = row

    config, fallback_body = parse_connector(raw_skill_md)
    result = run_ladder(config, fallback_body, tier1_fn=tier1_fetch)

    s3 = get_s3_client()
    stored = 0
    with get_conn() as conn, conn.cursor() as cur:
        for item in result.items:
            storage_path = _download_and_store(s3, item.image_url, str(connector_id))
            if storage_path is None:
                continue
            cur.execute(
                """
                INSERT INTO images (connector_id, job_id, owner_id, image_url, storage_path, scraped_at)
                VALUES (%s, %s, %s, %s, %s, now())
                RETURNING id
                """,
                (connector_id, job_id, owner_id, item.image_url, storage_path),
            )
            image_id = cur.fetchone()[0]
            if item.title:
                cur.execute(
                    "INSERT INTO image_metadata (image_id, title) VALUES (%s, %s)",
                    (image_id, item.title),
                )
            stored += 1
        conn.commit()

    stats = json.dumps({"items_found": len(result.items), "items_stored": stored, "diagnostics": result.diagnostics})
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE jobs SET state = 'succeeded', finished_at = now(), tier_reached = %s, stats = %s::jsonb
            WHERE id = %s
            """,
            (result.tier_reached, stats, job_id),
        )
        conn.commit()


def _download_and_store(s3, image_url: str, connector_id: str) -> str | None:
    resp = requests.get(image_url, timeout=DOWNLOAD_TIMEOUT)
    resp.raise_for_status()
    content = resp.content

    digest = hashlib.sha256(content).hexdigest()
    content_type = resp.headers.get("content-type", "application/octet-stream").split(";")[0]
    ext = mimetypes.guess_extension(content_type) or ""
    key = f"{connector_id}/{digest}{ext}"

    s3.put_object(Bucket=BUCKET, Key=key, Body=content, ContentType=content_type)
    return key
