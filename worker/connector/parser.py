"""Splits a skill.md into its deterministic frontmatter config and its
markdown fallback body (design doc §2). The body is never parsed here — it is
opaque, untrusted text carried through to the selector-repair agent only when
strict selectors fail (see agents/selector_repair.py, Phase 11).
"""

from __future__ import annotations

import frontmatter

from .schema import ConnectorConfig


def parse_connector(raw_markdown: str) -> tuple[ConnectorConfig, str]:
    post = frontmatter.loads(raw_markdown)
    config = ConnectorConfig.model_validate(post.metadata)
    return config, post.content
