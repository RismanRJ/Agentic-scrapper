import json

import pytest

from agents import llm

SCHEMA = {"type": "object", "properties": {"_items": {"type": "string"}}}


def test_defaults_to_anthropic(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    seen = {}

    def fake(system, user, schema, model):
        seen["model"] = model
        return {"_items": "quotes"}

    monkeypatch.setattr(llm, "_anthropic", fake)
    assert llm.complete_json("sys", "usr", SCHEMA) == {"_items": "quotes"}
    assert seen["model"] == "claude-opus-5"


def test_unsupported_provider_is_rejected(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "carrier-pigeon")
    with pytest.raises(llm.LLMError, match="unsupported"):
        llm.complete_json("sys", "usr", SCHEMA)


def test_openai_compatible_posts_expected_shape(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_MODEL", "llama3.1")
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    seen = {}

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": json.dumps({"_items": "products"})}}]}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.update(url=url, headers=headers, body=json)
        return _Resp()

    monkeypatch.setattr(llm.requests, "post", fake_post)
    out = llm.complete_json("sys", "usr", SCHEMA)

    assert out == {"_items": "products"}
    assert seen["url"] == "http://localhost:11434/v1/chat/completions"
    assert seen["body"]["model"] == "llama3.1"
    assert seen["body"]["response_format"]["type"] == "json_schema"
    # a local Ollama/vLLM server needs no key — don't send an empty header
    assert "Authorization" not in seen["headers"]


def test_openai_compatible_sends_key_when_present(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    seen = {}

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "{}"}}]}

    monkeypatch.setattr(
        llm.requests, "post",
        lambda url, headers=None, json=None, timeout=None: (seen.update(headers=headers), _Resp())[1],
    )
    llm.complete_json("sys", "usr", SCHEMA)
    assert seen["headers"]["Authorization"] == "Bearer sk-test"


def test_derive_mapping_goes_through_the_gateway(monkeypatch):
    """metadata_map must not talk to any provider directly."""
    from agents import metadata_map as mm

    seen = {}

    def fake_complete(system, user, schema):
        seen.update(system=system, user=user, schema=schema)
        return {"_items": "quotes", "title": "author.name"}

    monkeypatch.setattr(mm.llm, "complete_json", fake_complete)
    out = mm.derive_mapping({"quotes": [{"author": {"name": "x"}}]}, ["title", "price"])

    assert out["_items"] == "quotes"
    assert "title" in seen["schema"]["properties"]
    assert "price" in seen["schema"]["properties"]
    assert seen["schema"]["required"] == ["_items"]
