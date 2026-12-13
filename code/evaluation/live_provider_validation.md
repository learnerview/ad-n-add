# Live Provider Smoke Validation (supplemental)

This report is supplemental. It does **not** describe the run that produced the
submitted `output.csv`; the release output is the deterministic offline run
covered by `evaluation.md`, `usage_report.md`, and `quality_metrics.md`.

## Setup

- Provider: Groq, OpenAI-compatible endpoint
- Model: `openai/gpt-oss-20b`
- Protocol: native tool/function calling
- Date: 2026-12-13
- Input: first six cases of `sample_marketing_requests.csv`
- Client pacing: `ORCHESTRATE_LLM_TPM=8000`, `ORCHESTRATE_LLM_EST_TOKENS=1900`,
  `ORCHESTRATE_LLM_MIN_INTERVAL=0.5`, retries enabled with `Retry-After`
  handling

## Result

| Measure | Value |
| --- | ---: |
| Cases | 6 |
| Agentic decisions | 3 |
| Local fallbacks | 3 |
| Provider calls | 16 |
| Input tokens | 27,934 |
| Output tokens | 1,925 |
| Total tokens | 29,859 |
| Estimated cost | $0.005442 |
| Cache hits | 1 |
| Provider failures | 2 |

The initial run exposed three issues that were fixed in the agent loop:

1. Native tool calls were being forced through the legacy text-JSON protocol;
   the client now sends `tools` and parses `tool_calls` for OpenAI-compatible
   providers.
2. Some submissions cited the tool name (`inspect_candidate`) instead of the
   returned record IDs; the validator now resolves those citations to the
   actual records returned for that exact candidate, while still rejecting
   uninspected or fabricated citations.
3. Verbose decision summaries were rejected by a 360-character cap; the agent
   now clips the stored summary to a 600-character cap instead of discarding a
   valid plan.

After those fixes, the previously invalid sample case replayed as an agentic
decision. The two remaining fallbacks were HTTP 429 responses from the
provider's free-tier 8,000 tokens-per-minute limit. The client now paces calls,
honors `Retry-After`, and backs off, but a full 500-case live run would take
several hours on that tier, so it was not used for the release output.

## Why the release uses the offline planner

The deterministic offline planner already matches all 37 public worked plans
exactly, including every funded placement and amount, and passes 500/500
independent evaluator checks. Running the same cases through a rate-limited
free-tier model cannot improve on that public regression and introduces
provider latency and variance. Hosted inference should be re-baselined against
this regression set before production use, with a provider tier sized for the
batch.
