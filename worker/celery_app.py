"""Celery app for the scrape/ML workers. Consumes protocol-v2 task messages
enqueued by the Go orchestrator (see gateway/internal/jobs/celery.go) — Redis
is the only shared contract between the two services (design doc §1a).

No result backend is configured: results are never read back through Celery.
Workers write job state and outputs directly to Postgres, which stays the
single source of truth the Go orchestrator reads from.
"""

import os

from celery import Celery

# Falls back to a default rather than KeyError-ing so tasks.py stays
# importable (and its non-Celery logic testable) without a real broker —
# docker-compose always sets REDIS_URL for the actual worker process.
app = Celery("scraper_worker", broker=os.environ.get("REDIS_URL", "redis://localhost:6379/0"))

app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_default_queue="scrape.light",
    # explicit, even though v2 is Celery's default — the Go producer targets
    # this protocol version specifically (see celery.go's envelope comment).
    task_protocol=2,
)

import ml_tasks  # noqa: E402,F401  (registers the `ml` queue task)
import probe_tasks  # noqa: E402,F401  (registers the connector-builder probe)
import scope_tasks  # noqa: E402,F401  (registers the connector-editor scoping pass)
import tasks  # noqa: E402,F401  (registers @app.task functions on import)
