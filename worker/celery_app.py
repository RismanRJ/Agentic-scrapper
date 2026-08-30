"""Celery app for the scrape/ML workers. Consumes protocol-v2 task messages
enqueued by the Go orchestrator (see gateway/internal/jobs/celery.go) — Redis
is the only shared contract between the two services (design doc §1a).

No result backend is configured: results are never read back through Celery.
Workers write job state and outputs directly to Postgres, which stays the
single source of truth the Go orchestrator reads from.
"""

import os

from celery import Celery

app = Celery("scraper_worker", broker=os.environ["REDIS_URL"])

app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_default_queue="scrape.light",
    # explicit, even though v2 is Celery's default — the Go producer targets
    # this protocol version specifically (see celery.go's envelope comment).
    task_protocol=2,
)

import tasks  # noqa: E402,F401  (registers @app.task functions on import)
