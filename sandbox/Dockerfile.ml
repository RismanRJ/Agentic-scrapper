# ML worker: CLIP embeddings + NSFW moderation (design doc §4b).
#
# Separate from Dockerfile.scraper on purpose. torch alone is ~800MB
# installed, and scrape jobs must not pay that: the scraper image stays
# ~950MB and starts fast, while this one carries the ML stack and consumes
# its own `ml` queue. It also means ML capacity can be scaled (or moved to
# GPU) independently of scraping.
#
# This image never scrapes and is never on the sandbox network — it reads
# already-stored bytes from MinIO, so it needs no egress to target sites.
FROM python:3.12-slim

WORKDIR /app

# CPU-only torch: the default index pulls CUDA wheels (~4GB of them) that a
# CPU container can never use. Installed first from that index, then the
# rest from requirements-ml.txt — pip sees torch already satisfied and skips
# re-downloading it, so the dependency list stays in one place.
#
# Note: no bare `pkg>=x.y` on a RUN line — the shell reads `>` as a redirect
# and silently writes a file named "=x.y" instead of applying the version
# constraint. That's why the versions live in the requirements file.
COPY requirements.txt requirements-ml.txt ./
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch \
    && pip install --no-cache-dir -r requirements-ml.txt

COPY . .

# Models download on first use into this volume-mounted cache rather than
# being baked in — keeps the image smaller, and a rebuild doesn't re-download
# ~700MB of weights.
ENV HF_HOME=/models

CMD ["celery", "-A", "celery_app", "worker", "--loglevel=info", "-Q", "ml", "--concurrency=1"]
