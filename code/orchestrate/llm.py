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
import urllib.error
import urllib.request
from pathlib import Path

from .config import LLMConfig
from .usage import TokenTracker

logger = logging.getLogger(__name__)


class LLMClient:
    def __init__(self, cfg: LLMConfig, tracker: TokenTracker):
        self.cfg = cfg
        self.tracker = tracker
        self.enabled = cfg.enabled and bool(cfg.api_key)
        if self.enabled:
            self.cfg.cache_dir.mkdir(parents=True, exist_ok=True)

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
    def _openai(self, system: str, user: str, json_mode: bool, image=None) -> str | None:
        base = self.cfg.base_url or "https://api.openai.com/v1"
        url = base.rstrip("/") + "/chat/completions"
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
            payload["reasoning_effort"] = "low"
        data = self._post(url, payload, {"Authorization": f"Bearer {self.cfg.api_key}"})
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
    def _post(self, url: str, payload: dict, headers: dict) -> dict:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "orchestrate-campaign-planner/1.0")
        for k, v in headers.items():
            req.add_header(k, v)
        last = None
        for _ in range(max(1, self.cfg.max_retries + 1)):
            try:
                with urllib.request.urlopen(req, timeout=self.cfg.timeout_s) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last = exc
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
