"""Optional model gateway (text + vision).

The deterministic engine always produces a valid plan. When a provider key is
configured, this client is used to interpret ambiguous wording and to describe
images/video frames. Responses are cached on disk and every call is metered.
Failures fall back to the deterministic path instead of raising.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import mimetypes
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from .config import LLMConfig
from .usage import TokenTracker

logger = logging.getLogger(__name__)

_OPENAI_COMPATIBLE_PROVIDERS = {
    "openai",
    "groq",
    "openrouter",
    "together",
    "fireworks",
    "azure",
    "deepseek",
    "mistral",
    "xai",
}


@dataclass
class ToolCall:
    """One provider-issued function call, with its raw JSON arguments."""

    id: str
    name: str
    arguments: str


@dataclass
class ToolCompletion:
    """A model turn that may contain prose, tool calls, or both."""

    content: str | None
    tool_calls: list[ToolCall]
    finish_reason: str | None = None


class LLMClient:
    def __init__(self, cfg: LLMConfig, tracker: TokenTracker):
        self.cfg = cfg
        self.tracker = tracker
        self.enabled = cfg.enabled and bool(cfg.api_key)
        self._lock = threading.Lock()
        self._last_request_at = 0.0
        self._last_tokens = 0
        self._recent_tokens: deque[tuple[float, int]] = deque()
        if self.enabled:
            self.cfg.cache_dir.mkdir(parents=True, exist_ok=True)

    @property
    def supports_tool_calling(self) -> bool:
        """True when the configured provider speaks the OpenAI tools protocol."""
        provider = (self.cfg.provider or "").casefold()
        return bool(self.enabled and provider in _OPENAI_COMPATIBLE_PROVIDERS)

    # ------------------------------------------------------------------ text
    def complete(self, system: str, user: str, json_mode: bool = False) -> str | None:
        if not self.enabled:
            return None
        cached = self._cache_get("text", system, user, json_mode)
        if cached is not None:
            self.tracker.record_cache_hit()
            return cached
        try:
            if self.cfg.provider in ("gemini", "google"):
                text = self._gemini(system, user, json_mode)
            elif self.cfg.provider in ("anthropic", "claude"):
                text = self._anthropic(system, user)
            else:
                text = self._openai(system, user, json_mode)
        except Exception as exc:
            self.tracker.record_failure()
            logger.warning(
                "model completion failed",
                extra={"provider": self.cfg.provider, "model": self.cfg.model, "error_type": type(exc).__name__},
            )
            return None
        if text:
            self._cache_put("text", system, user, json_mode, text)
        return text

    # ---------------------------------------------------------------- tools
    def chat_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
        *,
        tool_choice: str = "auto",
        max_tokens: int = 1200,
        cache: bool = True,
    ) -> ToolCompletion | None:
        """Run one OpenAI-compatible tool-calling turn.

        Returns ``None`` on any provider failure so callers can degrade safely.
        The full conversation (assistant tool-call turns and tool results) is
        supplied by the caller; this adapter only owns transport, metering, and
        response parsing.
        """
        if not self.enabled or not self.supports_tool_calling:
            return None
        payload: dict = {
            "model": self.cfg.model,
            "temperature": self.cfg.temperature,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
            "max_tokens": max_tokens,
        }
        if self.cfg.provider == "groq" and "gpt-oss" in self.cfg.model.casefold():
            payload["reasoning_effort"] = "low"
        cache_key = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        if cache:
            cached = self._cache_get("tools", cache_key, "")
            if cached is not None:
                try:
                    data = json.loads(cached)
                except (TypeError, ValueError):
                    data = None
                if isinstance(data, dict):
                    self.tracker.record_cache_hit()
                    return _tool_completion_from_dict(data)
        try:
            data = self._post(self._openai_url(), payload, self._openai_headers())
        except Exception as exc:
            self.tracker.record_failure()
            logger.warning(
                "tool completion failed",
                extra={
                    "provider": self.cfg.provider,
                    "model": self.cfg.model,
                    "error_type": type(exc).__name__,
                },
            )
            return None
        usage = data.get("usage", {})
        provider = "groq" if self.cfg.provider == "groq" else "openai"
        self.tracker.record(
            provider,
            self.cfg.model,
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
        )
        choice = (data.get("choices") or [{}])[0]
        completion = _tool_completion_from_message(choice.get("message", {}), choice.get("finish_reason"))
        if cache:
            self._cache_put("tools", cache_key, "", None, _tool_completion_to_json(completion))
        return completion

    # ----------------------------------------------------------------- vision
    def describe_image(self, path: str | os.PathLike, question: str) -> str | None:
        if not self.enabled or not os.path.exists(path):
            return None
        # Groq documents GPT-OSS 20B as text-only; avoid unsupported image calls.
        if (
            self.cfg.provider == "groq"
            and self.cfg.model.casefold() == "openai/gpt-oss-20b"
        ):
            return None
        p = Path(path)
        prompt = (
            "Describe only observable details of this ad creative that matter for the campaign "
            f"question. Question: {question}. Mention objects, people, text, and composition."
        )
        cached = self._cache_get("image", str(p), question)
        if cached is not None:
            self.tracker.record_cache_hit()
            return cached
        try:
            mime = mimetypes.guess_type(p.name)[0] or "image/jpeg"
            data = base64.b64encode(p.read_bytes()).decode("ascii")
            if self.cfg.provider in ("gemini", "google"):
                text = self._gemini(prompt, "", False, image=(mime, data))
            elif self.cfg.provider in ("anthropic", "claude"):
                text = self._anthropic(prompt, "", image=(mime, data))
            else:
                text = self._openai(prompt, "", False, image=(mime, data))
        except Exception as exc:
            self.tracker.record_failure()
            logger.warning(
                "model image request failed",
                extra={"provider": self.cfg.provider, "model": self.cfg.model, "error_type": type(exc).__name__},
            )
            return None
        if text:
            self._cache_put("image", str(p), question, None, text)
        return text

    # -------------------------------------------------------------- providers
    def _openai_url(self) -> str:
        base = self.cfg.base_url or "https://api.openai.com/v1"
        return base.rstrip("/") + "/chat/completions"

    def _openai_headers(self) -> dict:
        return {"Authorization": f"Bearer {self.cfg.api_key}"}

    def _openai(self, system: str, user: str, json_mode: bool, image=None) -> str | None:
        url = self._openai_url()
        content = [{"type": "text", "text": prompt_or(user)}]
        if image:
            mime, b64 = image
            content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
        payload = {
            "model": self.cfg.model,
            "temperature": self.cfg.temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content if image else user},
            ],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if self.cfg.provider == "groq":
            payload["max_tokens"] = 500
            if "gpt-oss" in self.cfg.model.casefold():
                payload["reasoning_effort"] = "low"
        data = self._post(url, payload, self._openai_headers())
        usage = data.get("usage", {})
        provider = "groq" if self.cfg.provider == "groq" else "openai"
        self.tracker.record(provider, self.cfg.model, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        return (data.get("choices") or [{}])[0].get("message", {}).get("content")

    def _gemini(self, system: str, user: str, json_mode: bool, image=None) -> str | None:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.cfg.model}:generateContent"
            f"?key={self.cfg.api_key}"
        )
        parts: list[dict] = [{"text": prompt_or(user)}]
        if image:
            mime, b64 = image
            parts.append({"inline_data": {"mime_type": mime, "data": b64}})
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": self.cfg.temperature},
        }
        if json_mode:
            payload["generationConfig"]["response_mime_type"] = "application/json"
        data = self._post(url, payload, {})
        usage = data.get("usageMetadata", {})
        self.tracker.record("google", self.cfg.model, usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0))
        candidates = data.get("candidates") or []
        if not candidates:
            return None
        return "".join(p.get("text", "") for p in candidates[0].get("content", {}).get("parts", []))

    def _anthropic(self, system: str, user: str, image=None) -> str | None:
        url = "https://api.anthropic.com/v1/messages"
        content: list[dict] = [{"type": "text", "text": prompt_or(user)}]
        if image:
            mime, b64 = image
            content.insert(0, {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
        payload = {
            "model": self.cfg.model,
            "max_tokens": 700,
            "temperature": self.cfg.temperature,
            "system": system,
            "messages": [{"role": "user", "content": content}],
        }
        data = self._post(url, payload, {"x-api-key": self.cfg.api_key, "anthropic-version": "2023-06-01"})
        usage = data.get("usage", {})
        self.tracker.record("anthropic", self.cfg.model, usage.get("input_tokens", 0), usage.get("output_tokens", 0))
        blocks = data.get("content") or []
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")

    # ------------------------------------------------------------------ http
    def _throttle(self) -> None:
        """Pace calls to stay inside a configured RPM/TPM budget.

        Disabled by default (all limits zero). Production deployments should set
        ``ORCHESTRATE_LLM_RPM``/``ORCHESTRATE_LLM_TPM`` to the provider tier's
        published limits so the agent degrades to waiting instead of burning
        retries on HTTP 429 responses.
        """
        rpm = max(0, int(self.cfg.max_requests_per_minute))
        tpm = max(0, int(self.cfg.max_tokens_per_minute))
        interval = max(0.0, float(self.cfg.min_interval_s))
        if rpm > 0:
            interval = max(interval, 60.0 / rpm)
        if not interval and not tpm:
            return
        with self._lock:
            now = time.monotonic()
            if interval:
                wait = self._last_request_at + interval - now
                if wait > 0:
                    time.sleep(wait)
                    now = time.monotonic()
            if tpm > 0:
                estimate = max(int(self.cfg.estimated_tokens_per_call), self._last_tokens, 1)
                estimate = int(estimate * 1.15) + 200
                cutoff = now - 60.0
                while self._recent_tokens and self._recent_tokens[0][0] < cutoff:
                    self._recent_tokens.popleft()
                while self._recent_tokens and sum(t for _, t in self._recent_tokens) + estimate > tpm:
                    wait = self._recent_tokens[0][0] + 60.0 - now
                    if wait <= 0:
                        self._recent_tokens.popleft()
                        continue
                    time.sleep(wait)
                    now = time.monotonic()
                    cutoff = now - 60.0
                    while self._recent_tokens and self._recent_tokens[0][0] < cutoff:
                        self._recent_tokens.popleft()
            self._last_request_at = time.monotonic()

    def _note_tokens(self, tokens: int) -> None:
        if tokens > 0:
            self._last_tokens = int(tokens)
            self._recent_tokens.append((time.monotonic(), int(tokens)))

    def _post(self, url: str, payload: dict, headers: dict) -> dict:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "orchestrate-campaign-planner/1.0")
        for k, v in headers.items():
            req.add_header(k, v)
        last = None
        for attempt in range(max(1, self.cfg.max_retries + 1)):
            self._throttle()
            try:
                with urllib.request.urlopen(req, timeout=self.cfg.timeout_s) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                self._note_tokens(_usage_tokens(data.get("usage") or {}))
                return data
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    base = _retry_after_seconds(exc)
                    backoff = min(20.0, 2.0 * (2 ** attempt))
                    time.sleep(max(base, backoff))
                    last = exc
                    continue
                # Retry transient gateway failures, but never replay a
                # deterministic 4xx (bad payload, unsupported parameter, auth).
                if exc.code not in (408, 409) and 400 <= exc.code < 500:
                    raise
                last = exc
                time.sleep(min(30.0, 0.5 * (2 ** attempt)))
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last = exc
                time.sleep(min(30.0, 0.5 * (2 ** attempt)))
        raise last if last else RuntimeError("llm request failed")

    # ----------------------------------------------------------------- cache
    def _key(self, kind: str, a: str, b: str, c=None) -> Path:
        raw = json.dumps([self.cfg.provider, self.cfg.model, kind, a, b, c], ensure_ascii=False)
        return self.cfg.cache_dir / (hashlib.sha256(raw.encode("utf-8")).hexdigest() + ".json")

    def _cache_get(self, kind: str, a: str, b: str, c=None) -> str | None:
        path = self._key(kind, a, b, c)
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8")).get("text")
            except (json.JSONDecodeError, OSError):
                return None
        return None

    def _cache_put(self, kind: str, a: str, b: str, c, text: str) -> None:
        try:
            self._key(kind, a, b, c).write_text(json.dumps({"text": text}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


def prompt_or(user: str) -> str:
    return user if user else "Describe the image."


def _tool_completion_from_message(message: dict, finish_reason: str | None) -> ToolCompletion:
    raw_calls = message.get("tool_calls") or []
    calls: list[ToolCall] = []
    for call in raw_calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function") or {}
        name = str(function.get("name") or "").strip()
        if not name:
            continue
        arguments = function.get("arguments")
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments or {}, ensure_ascii=False)
        calls.append(ToolCall(id=str(call.get("id") or ""), name=name, arguments=arguments))
    content = message.get("content")
    return ToolCompletion(
        content=content if isinstance(content, str) else None,
        tool_calls=calls,
        finish_reason=finish_reason,
    )


def _tool_completion_from_dict(data: dict) -> ToolCompletion:
    calls = [
        ToolCall(
            id=str(call.get("id") or ""),
            name=str(call.get("name") or ""),
            arguments=str(call.get("arguments") or "{}"),
        )
        for call in data.get("tool_calls") or []
        if isinstance(call, dict) and call.get("name")
    ]
    content = data.get("content")
    return ToolCompletion(
        content=content if isinstance(content, str) else None,
        tool_calls=calls,
        finish_reason=data.get("finish_reason"),
    )


def _tool_completion_to_json(completion: ToolCompletion) -> str:
    return json.dumps(
        {
            "content": completion.content,
            "finish_reason": completion.finish_reason,
            "tool_calls": [
                {"id": call.id, "name": call.name, "arguments": call.arguments}
                for call in completion.tool_calls
            ],
        },
        ensure_ascii=False,
    )


def _usage_tokens(usage: dict) -> int:
    if not isinstance(usage, dict):
        return 0
    total = usage.get("total_tokens")
    if isinstance(total, (int, float)) and total > 0:
        return int(total)
    return int(
        usage.get("prompt_tokens", usage.get("input_tokens", usage.get("promptTokenCount", 0))) or 0
    ) + int(
        usage.get("completion_tokens", usage.get("output_tokens", usage.get("candidatesTokenCount", 0))) or 0
    )


def _retry_after_seconds(exc: urllib.error.HTTPError) -> float:
    header = ""
    try:
        header = (exc.headers or {}).get("Retry-After", "")
    except Exception:
        header = ""
    try:
        if header:
            return max(0.0, min(60.0, float(header)))
    except (TypeError, ValueError):
        pass
    try:
        body = exc.read().decode("utf-8", "replace")
    except Exception:
        body = ""
    match = re.search(r"(?:try again in|in)\s+([\d.]+)\s*s", body, re.I)
    if match:
        try:
            return max(0.0, min(60.0, float(match.group(1))))
        except ValueError:
            pass
    return 5.0
