"""Dedupe stage (design doc §4b).

Two kinds of record need two kinds of identity:

  with an image  - perceptual hash, so a re-encoded or rescaled copy of the
                   same picture still collides.
  without one    - content hash over the connector-declared fields, since
                   there are no pixels to hash. Exact-match only; near-
                   duplicate text detection would need shingling/minhash and
                   is not built until something actually needs it.

Both return a hex string stored on the item, so the caller compares against
what the owner already has rather than this module holding any state.
"""

from __future__ import annotations

import hashlib
import io
import json


def content_hash(fields: dict) -> str:
    """Stable hash of a record's fields. sort_keys matters: dict ordering
    must not change a record's identity between runs."""
    canonical = json.dumps(fields, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def perceptual_hash(image_bytes: bytes) -> str | None:
    """pHash of an image, or None if it isn't decodable as one.

    Imported lazily so the non-image path doesn't require Pillow/imagehash.
    """
    try:
        import imagehash
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as img:
            return str(imagehash.phash(img))
    except Exception:
        # A record whose image won't decode is still a valid record — it just
        # falls back to content-hash identity.
        return None


def hamming_distance(a: str, b: str) -> int:
    """Bit distance between two hex pHash strings; lower means more similar."""
    if len(a) != len(b):
        raise ValueError("hashes must be the same length")
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def is_near_duplicate(candidate: str, existing: list[str], threshold: int = 5) -> bool:
    """True if `candidate` is within `threshold` bits of anything in
    `existing`. 5/64 bits is the commonly used pHash cutoff — tight enough to
    ignore unrelated images, loose enough to catch re-encodes.

    ponytail: linear scan. Fine for a per-owner set; if libraries grow past
    tens of thousands of images, index the hashes (BK-tree or pgvector over
    hash bits) instead of scanning.
    """
    return any(hamming_distance(candidate, e) <= threshold for e in existing)
