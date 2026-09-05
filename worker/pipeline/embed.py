"""Embedding stage (design doc §4b, feeding §8's visual clustering).

CLIP encodes images and text into the SAME 512-dim space, which is what
makes it the right choice now that records aren't necessarily images: a
text-only record and an image record end up directly comparable, so
clustering a mixed feed works without two separate vector spaces.

The model loads once per worker process and is reused — it's ~350MB and
several seconds to initialize, so loading per item would dominate runtime.
"""

from __future__ import annotations

import io
import threading

MODEL_ID = "openai/clip-vit-base-patch32"
EMBEDDING_DIM = 512  # must match item_embeddings.vector(512)
# CLIP truncates at 77 tokens; trim first so long text doesn't error out.
MAX_TEXT_CHARS = 300

_model = None
_processor = None
_lock = threading.Lock()


def _load():
    """Lazy, thread-safe, once per process."""
    global _model, _processor
    if _model is None:
        with _lock:
            if _model is None:
                import torch
                from transformers import CLIPModel, CLIPProcessor

                torch.set_num_threads(1)  # one Celery task at a time; avoid thrash
                _model = CLIPModel.from_pretrained(MODEL_ID)
                _model.eval()
                _processor = CLIPProcessor.from_pretrained(MODEL_ID)
    return _model, _processor


def embed_image(image_bytes: bytes) -> list[float] | None:
    try:
        import torch
        from PIL import Image

        model, processor = _load()
        with Image.open(io.BytesIO(image_bytes)) as img:
            inputs = processor(images=img.convert("RGB"), return_tensors="pt")
        with torch.no_grad():
            features = model.get_image_features(**inputs)
        return _normalized(features)
    except Exception:
        return None


def embed_text(text: str) -> list[float] | None:
    if not text or not text.strip():
        return None
    try:
        import torch

        model, processor = _load()
        inputs = processor(
            text=[text[:MAX_TEXT_CHARS]], return_tensors="pt", padding=True, truncation=True
        )
        with torch.no_grad():
            features = model.get_text_features(**inputs)
        return _normalized(features)
    except Exception:
        return None


def _normalized(features) -> list[float]:
    """L2-normalize so cosine similarity is a plain dot product — which is
    what the pgvector HNSW index on item_embeddings is built for.

    transformers 5.x returns a BaseModelOutputWithPooling from
    get_*_features() where 4.x returned a bare tensor, so unwrap
    pooler_output when it's there rather than pinning to one major version.
    """
    tensor = getattr(features, "pooler_output", features)
    normalized = tensor / tensor.norm(p=2, dim=-1, keepdim=True)
    return normalized[0].tolist()


def text_for_item(fields: dict) -> str:
    """Flatten a record's fields into one string to embed.

    Keys are included alongside values: "author: Albert Einstein" carries
    more signal than the bare name, and it keeps embeddings comparable
    across connectors that name the same concept differently.
    """
    parts = []
    for key, value in fields.items():
        if isinstance(value, str) and value.strip():
            parts.append(f"{key}: {value}")
        elif isinstance(value, (list, tuple)):
            joined = ", ".join(str(v) for v in value if v)
            if joined:
                parts.append(f"{key}: {joined}")
    return " | ".join(parts)
