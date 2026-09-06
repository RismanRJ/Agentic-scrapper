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
from pipeline import dedupe, health, normalize, observe, palette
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
        # The run that most needs an account of itself is the one that
        # died, so this is recorded before anything else gives up.
        _log_failure(job_id, str(e))
        notify_job_finished(job_id, "failed", str(e)[:400])
        raise


def _run(job_id: str) -> None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.id, c.raw_skill_md, c.owner_id, c.risk_tier, c.name, c.capture_images
            FROM jobs j JOIN connectors c ON c.id = j.connector_id
            WHERE j.id = %s
            """,
            (job_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise ValueError(f"job {job_id} or its connector no longer exists")
    connector_id, raw_skill_md, owner_id, risk_tier, connector_name, capture_images = row

    log(job_id, owner_id, f"reading {connector_name}")
    if not capture_images:
        log(job_id, owner_id, "images off — fetching data only")

    items, tier_reached, diagnostics, network_json = _run_sandboxed(
        job_id, raw_skill_md, risk_tier, capture_images
    )
    log(job_id, owner_id, f"got {len(items)} record(s) from the page (tier {tier_reached})")
    for d in diagnostics:
        log(job_id, owner_id, d, level="warn")
    if network_json:
        log(job_id, owner_id, f"captured {len(network_json)} API response(s) from the page")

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
    skipped_duplicate = 0
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT storage_bytes_cap FROM quotas WHERE user_id = %s", (owner_id,))
        cap_row = cur.fetchone()
        storage_cap = cap_row[0] if cap_row else None

        cur.execute("SELECT COALESCE(SUM(size_bytes), 0) FROM items WHERE owner_id = %s", (owner_id,))
        running_total = cur.fetchone()[0]

        # Dedupe compares against what this owner already has (§4b).
        cur.execute(
            "SELECT phash FROM items WHERE owner_id = %s AND phash IS NOT NULL", (owner_id,)
        )
        known_phashes = [r[0] for r in cur.fetchall()]
        cur.execute(
            "SELECT content_hash FROM items WHERE owner_id = %s AND content_hash IS NOT NULL",
            (owner_id,),
        )
        known_content = {r[0] for r in cur.fetchall()}

        # Before dedupe: what was on the page is what was observed, whether
        # or not its image is worth storing again. This is the line that
        # turns a repeat run from waste into the product.
        observed_items = [
            {
                "fields": normalize.normalize_fields(
                    it.get("fields") or {}, it.get("source_url")
                ),
                "image_url": it.get("image_url"),
                "source_url": it.get("source_url"),
            }
            for it in items
        ]
        changes = observe.record(cur, connector_id, owner_id, job_id, observed_items)
        if changes:
            kinds: dict[str, int] = {}
            for ch in changes:
                kinds[ch["kind"]] = kinds.get(ch["kind"], 0) + 1
            log(job_id, owner_id,
                "changes since last run: "
                + ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(kinds.items())))
        else:
            log(job_id, owner_id, "nothing changed since the last run")

        for item in items:
            fields = normalize.normalize_fields(item.get("fields") or {}, item.get("source_url"))
            # Payload-derived fields win over DOM-scraped ones: §7's premise
            # is that a site's own JSON is more stable than its markup.
            mapped = metadata_by_url.get(item.get("image_url") or "", {})
            fields.update({k: v for k, v in mapped.items() if v is not None})

            image_bytes = base64.b64decode(item["image_b64"]) if item.get("image_b64") else None
            size = len(image_bytes) if image_bytes else 0

            if image_bytes and storage_cap is not None and running_total + size > storage_cap:
                diagnostics.append(
                    f"stopped storing: owner's storage_bytes_cap ({storage_cap}) would be exceeded"
                )
                break

            # Identity: pixels when we have them, field content otherwise.
            phash = dedupe.perceptual_hash(image_bytes) if image_bytes else None
            chash = dedupe.content_hash(fields) if fields else None
            if phash and dedupe.is_near_duplicate(phash, known_phashes):
                skipped_duplicate += 1
                continue
            if not phash and chash and chash in known_content:
                skipped_duplicate += 1
                continue

            storage_path = None
            palette_colors = None
            if image_bytes:
                storage_path = _store(s3, image_bytes, item["content_type"], str(connector_id))
                palette_colors = palette.extract_palette(image_bytes)

            cur.execute(
                """
                INSERT INTO items (connector_id, job_id, owner_id, source_url, fields,
                                   image_url, storage_path, size_bytes, phash, palette,
                                   content_hash, raw_json_ref, scraped_at)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s::jsonb, %s, %s, now())
                """,
                (
                    connector_id, job_id, owner_id, item.get("source_url"),
                    json.dumps(fields), item.get("image_url"), storage_path, size,
                    phash, json.dumps(palette_colors) if palette_colors else None,
                    chash, raw_json_ref,
                ),
            )

            if phash:
                known_phashes.append(phash)
            if chash:
                known_content.add(chash)
            running_total += size
            stored += 1
        conn.commit()

    # Hand off to the ML queue (§4b): embeddings + moderation run on
    # worker-ml so torch never blocks a scrape. Failing to enqueue must not
    # fail a job whose records are already stored.
    if stored:
        try:
            app.send_task("tasks.enrich_items", args=[job_id], queue="ml")
        except Exception as e:  # noqa: BLE001
            diagnostics.append(f"ml enrichment not enqueued: {e}")

    # Judged against this connector's own history: twelve products is
    # healthy for a drops page and catastrophic for a 500-item catalogue.
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT (stats->>'items_found')::int
            FROM jobs
            WHERE connector_id = %s AND state = 'succeeded' AND stats IS NOT NULL
              AND id <> %s
            ORDER BY finished_at DESC LIMIT %s
            """,
            (connector_id, job_id, health.HISTORY_RUNS),
        )
        history = [r[0] for r in cur.fetchall() if r[0] is not None]
        status, detail = health.assess(len(items), history)
        cur.execute(
            """
            UPDATE connectors
            SET health = %s, health_detail = %s, health_checked_at = now(),
                last_item_count = %s
            WHERE id = %s
            """,
            (status, detail, len(items), connector_id),
        )
        conn.commit()
    log(job_id, owner_id, f"health: {detail}", level="info" if status == "ok" else "warn")
    if status != "ok":
        notify(owner_id, f"connector_{status}",
               f"{connector_name} looks {status}", detail, job_id)

    stats = json.dumps({
        "health": status,
        "changes_detected": len(changes),
        "items_found": len(items),
        "items_stored": stored,
        "items_deduplicated": skipped_duplicate,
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

    log(job_id, owner_id, f"done — {stored} new record(s) stored")
    notify_job_finished(job_id, "succeeded", f"{stored} records stored")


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


def _run_sandboxed(job_id: str, raw_skill_md: str, risk_tier: str | None = None,
                   capture_images: bool = True) -> tuple[list[dict], int, list[str], list[dict]]:
    resp = requests.post(
        f"{RUNNER_URL}/run",
        json={
            "job_id": job_id,
            "raw_skill_md": raw_skill_md,
            "tier": 1,
            "risk_tier": risk_tier,
            "capture_images": capture_images,
        },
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


def _log_failure(job_id: str, error: str) -> None:
    """Record why a run stopped, looking the owner up on the way.

    Separate from log() because the failure path cannot assume the caller
    ever got far enough to know who owns the job.
    """
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT owner_id FROM jobs WHERE id = %s", (job_id,))
            row = cur.fetchone()
            if row is None:
                return
            cur.execute(
                "INSERT INTO job_events (job_id, owner_id, level, message) "
                "VALUES (%s, %s, 'error', %s)",
                (job_id, row[0], error[:2000]),
            )
            conn.commit()
    except Exception:  # noqa: BLE001
        pass


def log(job_id, owner_id, message: str, level: str = "info") -> None:
    """Record a step as it happens.

    Written immediately rather than accumulated, because the moments
    someone most wants an account of a run are while it is still going and
    after it has died — and anything buffered until the end is absent for
    both.

    Never raises: an unrecorded step is worth less than the run producing
    it, and losing the run to a logging failure would be an absurd trade.
    """
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO job_events (job_id, owner_id, level, message) "
                "VALUES (%s, %s, %s, %s)",
                (job_id, owner_id, level, message[:2000]),
            )
            conn.commit()
    except Exception:  # noqa: BLE001
        pass


def notify(owner_id, kind: str, title: str, body: str, job_id=None) -> None:
    """A notification the user did not have to opt into.

    Health alerts are not the same as "your run finished": a broken
    connector is silently returning nothing, and the whole point is that
    nobody asked to be told. Never raises — the run is already recorded.
    """
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO notifications (user_id, kind, title, body, job_id) "
                "VALUES (%s, %s, %s, %s, %s)",
                (owner_id, kind, title[:200], body[:1000], job_id),
            )
            conn.commit()
    except Exception:  # noqa: BLE001
        pass


def notify_job_finished(job_id: str, state: str, detail: str) -> None:
    """Tell the owner their run finished, if they asked to be told.

    Opt-in per connector: a notification nobody asked for is noise, and
    noise is what makes people stop reading notifications. Never raises —
    the run is already recorded, and failing it over an unsent notice would
    trade something that matters for something that does not.
    """
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO notifications (user_id, kind, title, body, job_id)
                SELECT j.owner_id, %s, c.name || ' run ' || %s, %s, j.id
                FROM jobs j JOIN connectors c ON c.id = j.connector_id
                WHERE j.id = %s AND c.notify_on_finish
                """,
                (f"job_{state}", state, detail, job_id),
            )
            conn.commit()
    except Exception:  # noqa: BLE001
        pass
