"""Groq OpenAI-compatible gateway contract tests; no live provider calls."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

from orchestrate.config import LLMConfig
from orchestrate.llm import LLMClient
from orchestrate.usage import TokenTracker


def _client(tmp_path, *, retries=2):
    config = LLMConfig(
        enabled=True,
        provider="groq",
        model="openai/gpt-oss-20b",
        api_key="unit-test-key",
        base_url="https://api.groq.com/openai/v1",
        temperature=0,
        max_retries=retries,
        timeout_s=11,
        cache_dir=tmp_path,
    )
    tracker = TokenTracker()
    return LLMClient(config, tracker), tracker


def test_groq_chat_completion_request_and_usage_are_wired(tmp_path, monkeypatch):
    client, tracker = _client(tmp_path)
    calls = []
    body = {
        "choices": [{"message": {"content": '{"action":"final"}'}}],
        "usage": {"prompt_tokens": 123, "completion_tokens": 45},
    }

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(body).encode("utf-8")

    def fake_urlopen(request, timeout):
        calls.append((request, timeout))
        return FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    result = client.complete("system instructions", "case evidence", json_mode=True)

    assert result == '{"action":"final"}'
    assert len(calls) == 1
    request, timeout = calls[0]
    assert request.full_url == "https://api.groq.com/openai/v1/chat/completions"
    assert request.get_header("Authorization") == "Bearer unit-test-key"
    assert timeout == 11
    payload = json.loads(request.data)
    assert payload["model"] == "openai/gpt-oss-20b"
    assert payload["max_tokens"] == 500
    assert payload["reasoning_effort"] == "low"
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["messages"] == [
        {"role": "system", "content": "system instructions"},
        {"role": "user", "content": "case evidence"},
    ]
    totals = tracker.totals()
    assert totals["calls"] == 1
    assert totals["input_tokens"] == 123
    assert totals["output_tokens"] == 45
    assert totals["unpriced_calls"] == 0
    assert totals["cost_known"] is True
    assert totals["cost_usd"] == pytest.approx(
        (123 / 1_000_000) * 0.17 + (45 / 1_000_000) * 0.36
    )


def test_groq_provider_failure_retries_then_records_failure(tmp_path, monkeypatch):
    client, tracker = _client(tmp_path, retries=2)
    calls = []

    def failing_urlopen(_request, timeout):
        calls.append(timeout)
        raise urllib.error.URLError("simulated offline provider")

    monkeypatch.setattr(urllib.request, "urlopen", failing_urlopen)

    assert client.complete("system instructions", "case evidence") is None
    assert calls == [11, 11, 11]
    assert tracker.totals()["failures"] == 1
    assert tracker.totals()["calls"] == 0


def test_groq_text_only_model_skips_image_request(tmp_path, monkeypatch):
    client, _tracker = _client(tmp_path)
    image = tmp_path / "creative.png"
    image.write_bytes(b"not decoded by the skipped provider request")
    calls = []

    def unexpected_urlopen(request, timeout):
        calls.append((request, timeout))
        raise AssertionError("text-only Groq model must not receive image requests")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected_urlopen)

    assert client.describe_image(image, "Describe this creative") is None
    assert calls == []


def test_groq_native_tool_call_request_and_parse(tmp_path, monkeypatch):
    client, tracker = _client(tmp_path)
    calls = []
    body = {
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "inspect_candidate",
                                "arguments": '{"ad_id":"ad_1","scope_id":"scope_1"}',
                            },
                        }
                    ],
                },
            }
        ],
        "usage": {"prompt_tokens": 200, "completion_tokens": 20},
    }

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(body).encode("utf-8")

    def fake_urlopen(request, timeout):
        calls.append((request, timeout))
        return FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    tools = [
        {
            "type": "function",
            "function": {
                "name": "inspect_candidate",
                "description": "Inspect one candidate.",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "evidence"},
    ]

    result = client.chat_with_tools(messages, tools)
    assert client.supports_tool_calling is True
    assert result is not None
    assert result.content is None
    assert len(result.tool_calls) == 1
    call = result.tool_calls[0]
    assert (call.id, call.name) == ("call_1", "inspect_candidate")
    assert json.loads(call.arguments) == {"ad_id": "ad_1", "scope_id": "scope_1"}

    request, timeout = calls[0]
    payload = json.loads(request.data)
    assert payload["tools"] == tools
    assert payload["tool_choice"] == "auto"
    assert "response_format" not in payload
    assert payload["messages"] == messages
    assert payload["reasoning_effort"] == "low"
    assert timeout == 11
    assert tracker.totals()["calls"] == 1
    assert tracker.totals()["cost_known"] is True
