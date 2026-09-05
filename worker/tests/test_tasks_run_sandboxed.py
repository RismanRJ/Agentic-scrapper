import json

import pytest

import tasks


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def test_happy_path_returns_items(monkeypatch):
    stdout = json.dumps({"items": [{"image_url": "u", "image_b64": "YQ==", "content_type": "image/png"}], "tier_reached": 1, "diagnostics": []})
    monkeypatch.setattr(tasks.requests, "post", lambda *a, **k: _FakeResponse(
        {"exit_code": 0, "oom_killed": False, "timed_out": False, "stdout": stdout}
    ))
    items, tier, diagnostics, network_json = tasks._run_sandboxed("job-1", "raw-md")
    assert len(items) == 1
    assert tier == 1
    assert diagnostics == []


def test_timed_out_raises(monkeypatch):
    monkeypatch.setattr(tasks.requests, "post", lambda *a, **k: _FakeResponse(
        {"exit_code": None, "oom_killed": False, "timed_out": True, "stdout": ""}
    ))
    with pytest.raises(RuntimeError, match="timed out"):
        tasks._run_sandboxed("job-1", "raw-md")


def test_oom_killed_raises(monkeypatch):
    monkeypatch.setattr(tasks.requests, "post", lambda *a, **k: _FakeResponse(
        {"exit_code": 137, "oom_killed": True, "timed_out": False, "stdout": ""}
    ))
    with pytest.raises(RuntimeError, match="OOM-killed"):
        tasks._run_sandboxed("job-1", "raw-md")


def test_nonzero_exit_raises_with_sandboxed_error_message(monkeypatch):
    stdout = json.dumps({"error": "base_url resolves to a disallowed address"})
    monkeypatch.setattr(tasks.requests, "post", lambda *a, **k: _FakeResponse(
        {"exit_code": 1, "oom_killed": False, "timed_out": False, "stdout": stdout}
    ))
    with pytest.raises(RuntimeError, match="disallowed address"):
        tasks._run_sandboxed("job-1", "raw-md")
