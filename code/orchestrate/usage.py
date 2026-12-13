"""Token and cost accounting for the model layer."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# USD per 1M tokens (input, output) for common identifiers. Unknown models are
# reported as unpriced rather than silently treated as free. Groq list prices
# reflect the provider's published rates effective 2026-12-05; re-check before
# relying on the estimate for billing.
_PRICING = {
    "gpt-4o": (2.5, 10.0),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1": (2.0, 8.0),
    "gpt-4.1-mini": (0.40, 1.60),
    "o4-mini": (1.10, 4.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-1.5-flash": (0.075, 0.30),
    "claude-3-5-sonnet": (3.0, 15.0),
    "claude-sonnet-4": (3.0, 15.0),
    "gpt-oss-20b": (0.17, 0.36),
    "gpt-oss-120b": (0.33, 0.71),
}


def _price(model: str) -> Optional[tuple[float, float]]:
    model = (model or "").lower()
    for key in sorted(_PRICING, key=len, reverse=True):
        if key in model:
            return _PRICING[key]
    return None


@dataclass
class _Usage:
    provider: str
    model: str
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    unpriced_calls: int = 0

    def add(self, in_tok: int, out_tok: int, cost: Optional[float]) -> None:
        self.calls += 1
        self.input_tokens += in_tok
        self.output_tokens += out_tok
        if cost is None:
            self.unpriced_calls += 1
        else:
            self.cost_usd += cost


class TokenTracker:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], _Usage] = {}
        self.cache_hits = 0
        self.failures = 0

    def record(self, provider: str, model: str, input_tokens: int, output_tokens: int) -> None:
        price = _price(model)
        cost = None
        if price is not None:
            pin, pout = price
            cost = (input_tokens / 1_000_000) * pin + (output_tokens / 1_000_000) * pout
        key = (provider, model)
        self._rows.setdefault(key, _Usage(provider, model)).add(
            input_tokens, output_tokens, cost
        )

    def record_cache_hit(self) -> None:
        self.cache_hits += 1

    def record_failure(self) -> None:
        self.failures += 1

    def rows(self) -> list[_Usage]:
        return sorted(self._rows.values(), key=lambda r: (r.provider, r.model))

    def totals(self) -> dict:
        rows = self.rows()
        unpriced = sum(row.unpriced_calls for row in rows)
        return {
            "calls": sum(r.calls for r in rows),
            "input_tokens": sum(r.input_tokens for r in rows),
            "output_tokens": sum(r.output_tokens for r in rows),
            "total_tokens": sum(r.input_tokens + r.output_tokens for r in rows),
            "cost_usd": sum(r.cost_usd for r in rows),
            "unpriced_calls": unpriced,
            "cost_known": unpriced == 0,
            "cache_hits": self.cache_hits,
            "failures": self.failures,
        }

    def write_report(self, path: Path, n_requests: int, note: str = "") -> None:
        rows = self.rows()
        totals = self.totals()
        n = max(n_requests, 1)
        cost_known = bool(totals["cost_known"])
        lines = [
            "# Token Usage and Cost Report",
            "",
            f"Generated: {datetime.now(timezone.utc).isoformat()}",
            f"Requests in run: {n_requests}",
            "",
        ]
        if note:
            lines += [note, ""]
        if not rows:
            lines += [
                "No hosted model calls were required for this run. The planning service",
                "used its local evidence-based fallback policy; agentic investigation",
                "was inactive because no provider-backed model calls were made.",
                "",
            ]
        lines += [
            "| Provider | Model | Calls | Input tokens | Output tokens | Cost (USD) |",
            "| --- | --- | ---: | ---: | ---: | ---: |",
        ]
        for row in rows:
            cost = (
                f"{row.cost_usd:.6f}"
                if row.unpriced_calls == 0
                else f"unavailable ({row.unpriced_calls} unpriced)"
            )
            lines.append(
                f"| {row.provider} | {row.model} | {row.calls} | {row.input_tokens} | "
                f"{row.output_tokens} | {cost} |"
            )
        if not rows:
            lines.append("| (none) | (none) | 0 | 0 | 0 | not applicable |")
        lines += [
            "",
            "## Totals",
            "",
            f"- Total calls: {totals['calls']}",
            f"- Total input tokens: {totals['input_tokens']}",
            f"- Total output tokens: {totals['output_tokens']}",
            f"- Total tokens: {totals['total_tokens']}",
            f"- Cache hits: {totals['cache_hits']}",
            f"- Provider failures: {totals['failures']}",
            f"- Average tokens per request: {totals['total_tokens'] / n:.2f}",
        ]
        if cost_known:
            lines += [
                f"- Estimated total cost (USD): {totals['cost_usd']:.6f}",
                f"- Average cost per request (USD): {totals['cost_usd'] / n:.6f}",
            ]
        else:
            lines += [
                "- Estimated total cost (USD): unavailable",
                "- Average cost per request (USD): unavailable",
                f"- Unpriced calls: {totals['unpriced_calls']}",
            ]
        lines += [""]
        if cost_known:
            lines += [
                "Pricing uses published per-1M-token rates for known model identifiers.",
            ]
        else:
            lines += [
                "Cost is unavailable because at least one model identifier has no local",
                "price entry. The token counts are complete, but zero must not be read as",
                "free inference; use the provider's current price list for a cost estimate.",
            ]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
