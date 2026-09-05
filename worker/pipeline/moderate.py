"""Moderation stage (design doc §4b, §6).

Runs before an item can be shown to anyone but its owner, and gives
copyright/abuse takedowns a place to hook in.

Images only, for now. Text moderation would need a different model and a
policy decision about what "flagged" even means for scraped prose — and
nothing can reach another user's records today (boards are private, no
sharing implemented), so the gap isn't yet reachable. Text records are
marked 'clean' rather than left 'pending' so they don't sit in limbo, and
that choice is the thing to revisit the moment sharing ships.
"""

from __future__ import annotations

import io
import threading

MODEL_ID = "Falconsai/nsfw_image_detection"
CLEAN = "clean"
FLAGGED = "flagged"
PENDING = "pending"
# Label the model emits for unsafe content.
NSFW_LABEL = "nsfw"
# Above this confidence an image is withheld. Conservative: false positives
# only hide an image from a moodboard, false negatives publish it.
FLAG_THRESHOLD = 0.7

_classifier = None
_lock = threading.Lock()


def _load():
    global _classifier
    if _classifier is None:
        with _lock:
            if _classifier is None:
                from transformers import pipeline

                _classifier = pipeline("image-classification", model=MODEL_ID)
    return _classifier


def classify_image(image_bytes: bytes) -> str:
    """CLEAN / FLAGGED, or PENDING if the check couldn't run.

    An error returns PENDING rather than CLEAN: failing open would publish
    exactly the content moderation exists to catch.
    """
    try:
        from PIL import Image

        classifier = _load()
        with Image.open(io.BytesIO(image_bytes)) as img:
            results = classifier(img.convert("RGB"))

        for result in results:
            if result["label"].lower() == NSFW_LABEL and result["score"] >= FLAG_THRESHOLD:
                return FLAGGED
        return CLEAN
    except Exception:
        return PENDING
