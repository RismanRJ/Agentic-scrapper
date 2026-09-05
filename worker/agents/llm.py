"""Provider gateway: one JSON-returning completion call, any LLM backend.

Two wire formats cover essentially every provider, so there are two
implementations rather than one per vendor:

  anthropic  - official SDK (default)
  openai     - OpenAI-compatible /chat/completions, which Groq, Together,
               OpenRouter, DeepSeek, Mistral, Ollama and vLLM all speak.
               Raw HTTP on purpose: it works against any compatible server
               without pulling a vendor SDK per provider.

Configured by env:
  LLM_PROVIDER   anthropic | openai        (default anthropic)
  LLM_MODEL      model id                  (default per provider)
  LLM_BASE_URL   openai-compatible base    (e.g. http://localhost:11434/v1)
  LLM_API_KEY    key for the chosen provider
"""

from __future__ import annotations

import json
import os

import requests

DEFAULT_MODELS = {"anthropic": "claude-opus-5", "openai": "gpt-4o-mini"}
MAX_TOKENS = 16000
TIMEOUT = 120


class LLMError(RuntimeError):
    pass


def complete_json(system: str, user: str, schema: dict) -> dict:
    """Return the model's response parsed as JSON, constrained to `schema`."""
    provider = os.environ.get("LLM_PROVIDER", "anthropic").lower()
    if provider not in DEFAULT_MODELS:
        raise LLMError(f"unsupported LLM_PROVIDER {provider!r} (anthropic | openai)")

    model = os.environ.get("LLM_MODEL") or DEFAULT_MODELS[provider]
    if provider == "anthropic":
        return _anthropic(system, user, schema, model)
    return _openai_compatible(system, user, schema, model)


def _anthropic(system: str, user: str, schema: dict, model: str) -> dict:
    import anthropic  # lazy: only this path needs the SDK installed

    # Zero-arg client resolves ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, or an
    # `ant auth login` profile — don't hardcode a key.
    client = anthropic.Anthropic()
    response = client.messages.create(
        model=model,
        max_tokens=MAX_TOKENS,
        thinking={"type": "adaptive"},
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"format": {"type": "json_schema", "schema": schema}},
    )
    text = next(b.text for b in response.content if b.type == "text")
    return json.loads(text)


def _openai_compatible(system: str, user: str, schema: dict, model: str) -> dict:
    base_url = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get("LLM_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    resp = requests.post(
        f"{base_url}/chat/completions",
        headers=headers,
        timeout=TIMEOUT,
        json={
            "model": model,
            "max_tokens": MAX_TOKENS,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "mapping", "schema": schema, "strict": True},
            },
        },
    )
    resp.raise_for_status()
    return json.loads(resp.json()["choices"][0]["message"]["content"])
