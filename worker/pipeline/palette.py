"""Colour palette extraction (design doc §8) — images only.

Uses Pillow's own octree quantizer rather than k-means: it's one call, has no
numpy/sklearn dependency, and for "what colours is this image" the difference
is not visible in a moodboard. Swap in k-means if palettes ever look wrong.
"""

from __future__ import annotations

import io

DEFAULT_COLORS = 6


def extract_palette(image_bytes: bytes, colors: int = DEFAULT_COLORS) -> list[str] | None:
    """Dominant colours as hex strings, most common first. None if the bytes
    aren't a decodable image."""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as img:
            rgb = img.convert("RGB")
            quantized = rgb.quantize(colors=colors, method=Image.Quantize.FASTOCTREE)
            palette = quantized.getpalette() or []
            # getcolors returns (count, palette_index); sort by coverage
            counts = sorted(quantized.getcolors() or [], key=lambda c: c[0], reverse=True)

            out = []
            for _, idx in counts[:colors]:
                r, g, b = palette[idx * 3: idx * 3 + 3]
                out.append(f"#{r:02x}{g:02x}{b:02x}")
            return out or None
    except Exception:
        return None
