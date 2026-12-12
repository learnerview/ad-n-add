"""Token and cost accounting for the model layer."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# USD per 1M tokens (input, output) for common identifiers; unknown models cost 0.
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
}


def _price(model: str) -> tuple[float, float]:
    model = (model or "").lower()
    for key, value in _PRICING.items():
        if key in model:
            return value
    return (0.0, 0.0)


@dataclass
class _Usage:
    provider: str
    model: str
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, in_tok: int, out_tok: int, cost: float) -> None:
        self.calls += 1
        self.input_tokens += in_tok
        self.output_tokens += out_tok
        self.cost_usd += cost


class TokenTracker:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], _Usage] = {}

    def record(self, provider: str, model: str, input_tokens: int, output_tokens: int) -> None:
        pin, pout = _price(model)
        cost = (input_tokens / 1_000_000) * pin + (output_tokens / 1_000_000) * pout
        key = (provider, model)
        self._rows.setdefault(key, _Usage(provider, model)).add(input_tokens, output_tokens, cost)

    def rows(self) -> list[_Usage]:
        return sorted(self._rows.values(), key=lambda r: (r.provider, r.model))

    def totals(self) -> dict:
        rows = self.rows()
        return {
            "calls": sum(r.calls for r in rows),
            "input_tokens": sum(r.input_tokens for r in rows),
            "output_tokens": sum(r.output_tokens for r in rows),
            "total_tokens": sum(r.input_tokens + r.output_tokens for r in rows),
            "cost_usd": sum(r.cost_usd for r in rows),
        }

    def write_report(self, path: Path, n_requests: int, note: str = "") -> None:
        rows = self.rows()
        totals = self.totals()
        n = max(n_requests, 1)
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
                "No hosted model calls were required for this run. The agent used its",
                "deterministic evidence/metric/allocation engine plus optional LLM and",
                "vision hooks (enabled automatically when ORCHESTRATE_API_KEY or a",
                "provider key is present). All recommendations in this run are",
                "reproducible offline.",
                "",
            ]
        lines += [
            "| Provider | Model | Calls | Input tokens | Output tokens | Cost (USD) |",
            "| --- | --- | ---: | ---: | ---: | ---: |",
        ]
        for r in rows:
            lines.append(
                f"| {r.provider} | {r.model} | {r.calls} | {r.input_tokens} | {r.output_tokens} | {r.cost_usd:.6f} |"
            )
        if not rows:
            lines.append("| (none) | (none) | 0 | 0 | 0 | 0.000000 |")
        lines += [
            "",
            "## Totals",
            "",
            f"- Total calls: {totals['calls']}",
            f"- Total input tokens: {totals['input_tokens']}",
            f"- Total output tokens: {totals['output_tokens']}",
            f"- Total tokens: {totals['total_tokens']}",
            f"- Estimated total cost (USD): {totals['cost_usd']:.6f}",
            f"- Average tokens per request: {totals['total_tokens'] / n:.2f}",
            f"- Average cost per request (USD): {totals['cost_usd'] / n:.6f}",
            "",
            "Pricing uses published per-1M-token rates for known model identifiers;",
            "unknown identifiers are costed at 0 and should be read as provider list price.",
        ]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
