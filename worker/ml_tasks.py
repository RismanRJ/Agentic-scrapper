"""ML enrichment, consumed from the `ml` queue by worker-ml (§4b).

Split from the scrape task on purpose: embedding and moderation need torch,
scraping must not wait on them, and a slow/failed enrichment should never
fail a scrape that already stored its records. So the scrape task stores
items and enqueues this; this fills in embeddings and moderation verdicts
afterwards.

Reads image bytes back from MinIO rather than having them passed through
Redis — they're already stored, and megabytes of base64 through the broker
would be wasteful.
"""

from __future__ import annotations

from celery_app import app
from db import get_conn
from pipeline import embed, moderate
from storage import BUCKET, get_s3_client


@app.task(name="tasks.enrich_items")
def enrich_items(job_id: str) -> None:
    s3 = get_s3_client()

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT i.id, i.storage_path, i.fields
            FROM items i
            LEFT JOIN item_embeddings e ON e.item_id = i.id
            WHERE i.job_id = %s AND e.item_id IS NULL
            """,
            (job_id,),
        )
        rows = cur.fetchall()

        for item_id, storage_path, fields in rows:
            vector = None
            verdict = None

            if storage_path:
                image_bytes = _fetch(s3, storage_path)
                if image_bytes is not None:
                    vector = embed.embed_image(image_bytes)
                    verdict = moderate.classify_image(image_bytes)
            else:
                # Text-only record: same CLIP space as images, so a mixed
                # feed still clusters together (§8).
                vector = embed.embed_text(embed.text_for_item(fields or {}))
                # See moderate.py — no text classifier yet, and nothing can
                # reach another user's records while boards are private.
                verdict = moderate.CLEAN

            if vector is not None:
                cur.execute(
                    """
                    INSERT INTO item_embeddings (item_id, embedding)
                    VALUES (%s, %s)
                    ON CONFLICT (item_id) DO UPDATE SET embedding = EXCLUDED.embedding
                    """,
                    (item_id, str(vector)),
                )
            if verdict is not None:
                cur.execute(
                    "UPDATE items SET moderation_verdict = %s WHERE id = %s",
                    (verdict, item_id),
                )
        conn.commit()


def _fetch(s3, storage_path: str) -> bytes | None:
    try:
        return s3.get_object(Bucket=BUCKET, Key=storage_path)["Body"].read()
    except Exception:
        return None
