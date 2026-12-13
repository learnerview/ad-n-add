# Agentic Campaign Planner

This service turns each marketing request into an evidence-grounded campaign
plan. When a model provider is configured, a bounded decision agent investigates
the case through read-only tools, then prioritizes or defers eligible
ad-and-scope placements. A separate local allocation engine enforces the
client's budget, eligibility, spend caps, confirmed primary outcome, and
secondary-metric limit before a plan can be emitted.

The agent recommends; it never launches or spends. The local evidence fallback
is explicit and observable when a model is unavailable or returns invalid
output. It is an operational fallback, not a claim that the fallback is itself
an adaptive AI agent.

## Start here

From the repository root, install the runtime dependencies and run the complete
offline scored workflow:

```powershell
python -m pip install -r code/requirements.txt
python code/main.py --no-llm --quality
```

This produces `output.csv` plus the evaluator, usage, and sample-quality reports.
The offline mode is useful for reproducibility and safe development. It uses
the local evidence policy because it does not make hosted model calls.
See [reproduction and evaluation](docs/reproduction_and_evaluation.md) for the
exact scope of each report and [the decision reference](docs/decision_reference.md)
for the formulas and thresholds.

When `code.zip` is extracted as a standalone solution, place the supplied
`dataset/` directory beside `main.py`, then run from that extraction directory:

```powershell
python -m pip install -r requirements.txt
python main.py --no-llm --quality
```

In this layout, reports are written under `evaluation/`. The package detects
the checkout and flat-archive layouts so the same entry point uses the
appropriate dataset and report paths.

To run the agentic planner, configure a supported provider through environment
variables or an untracked `.env` file:

```powershell
$env:ORCHESTRATE_LLM_ENABLED = "auto"
$env:ORCHESTRATE_LLM_PROVIDER = "groq"
$env:ORCHESTRATE_API_KEY = "<provider-key>"
$env:ORCHESTRATE_LLM_BASE_URL = "https://api.groq.com/openai/v1"
$env:ORCHESTRATE_LLM_MODEL = "openai/gpt-oss-20b"
python code/main.py --quality
```

The client uses native tool/function calling for OpenAI-compatible providers,
including Groq `openai/gpt-oss-20b`, and a strict JSON action protocol for other
gateways. `openai/gpt-oss-20b` accepts text input only, so image requests use
the local measured-metadata fallback; choose a vision-capable model if semantic
image inspection is required. Set `ORCHESTRATE_LLM_TPM` and
`ORCHESTRATE_LLM_RPM` to the provider tier's published limits so the client
paces calls, honors `Retry-After`, and backs off instead of burning retries on
HTTP 429. See the
[Groq model specification](https://console.groq.com/docs/model/openai/gpt-oss-20b).

Never put a real key in source control, prompts, reports, or archives. Review
provider retention and data-processing terms before sending campaign data to a
hosted model. Configure `ORCHESTRATE_LLM_ENABLED=0` or use `--no-llm` to disable
hosted inference explicitly.

## Agent lifecycle

```text
request
  -> validate constraints and interpret request intent
  -> assemble cutoff-safe evidence
  -> bounded agent loop (up to 3 read-only tool calls, then a final proposal)
  -> validate candidate IDs and apply priority/defer guidance
  -> allocate within budget, eligibility, caps, and secondary limits
  -> build comparison, creative, citations, and rationale
  -> independent critic and request/plan validation
  -> CSV or HTTP response
```

The read-only tools are:

- `get_campaign_brief`
- `inspect_candidate`
- `inspect_comparison`
- `inspect_creative`

The model may investigate evidence, rank verified candidates, and defer a
verified candidate only when it cites 1-5 report/limit sources returned by
`inspect_candidate` for that same placement. Uninspected priorities, missing or
cross-candidate citations, malformed JSON, oversized responses, provider
failures, or invalid candidate choices trigger an explicit local-evidence
fallback. It cannot provide allocation amounts, create an ad or scope, rewrite
report values, invoke arbitrary SQL/shell/network tools, or execute a campaign.
Citations cover the decisive primary and secondary reports, the eligible scope
and cap, and the delivery records behind each funded placement. Every trace
records the planner mode, tool names, model-call count, candidate priorities
with their evidence IDs, deferred placements, and fallback reason when
applicable.

If a model priority overrides observed efficiency, the allocation trace marks
the result `priority_constrained`. Without a valid priority, the local order is
historical efficiency and stable ID tie-breaks. The model's ranking is not a
forecast or causal lift estimate.

### What remains a hard boundary

- `as_of` limits usable delivery, report, comparison, and video-segment records.
- Only campaign ads and eligible case scopes can be funded.
- Funded candidates need confirmed primary evidence and confirmed compliant
  secondary evidence.
- The allocator, not the model, sets amounts and reconciles the full budget.
- Effective spend limits are the tighter of the applicable scope and approved
  ad-specific caps.
- A deterministic critic and an independent evaluator recompute and check the
  final plan.
- Observational delivery history is not causal evidence of incremental lift.

These controls provide reliable execution without making rigid heuristics the
only decision-maker.

## Output contract

`output.csv` contains one row per request with this exact header:

```text
case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale
```

Every `_json` column is a JSON array. Empty collections are `[]`; unknown
measurements remain `null`, not zero. The challenge-owned problem statement and JSON field guide
provided with the kickoff pack define the full contract; they are not duplicated
in this archive.

## Commands

```powershell
python code/main.py --check
python code/main.py --input sample --limit 5 --no-llm
python code/main.py --input sample --quality --no-llm
python -m pytest code/tests -q
python -m ruff check code
```

`--limit` is intended for smoke tests and does not replace full-run evaluation.
Use `--out` to write a separate CSV. Do not hand-edit generated output.

## HTTP API

Start the API from the repository root:

```powershell
$env:PYTHONPATH = "code"
uvicorn orchestrate.interfaces.api:create_app --factory --port 8080
```

Endpoints:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/healthz` | Liveness |
| `GET` | `/readyz` | Dataset readiness, fingerprint, and counts |
| `GET` | `/v1/meta` | Runtime mode, model state, and batch limits |
| `GET` | `/v1/cases` | Available case IDs |
| `GET` | `/v1/cases/{case_id}` | Request and campaign brief |
| `POST` | `/v1/plans` | Plan a stored case or a scenario based on one |
| `POST` | `/v1/plans/batch` | Plan up to the configured batch size |

Example:

```powershell
$body = @{ case_id = "case_01" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8080/v1/plans `
  -ContentType "application/json" -Body $body
```

Authentication fails closed by default. Set `ORCHESTRATE_SERVICE_TOKEN` and send
`Authorization: Bearer <token>` on case and planning requests. When
`ORCHESTRATE_REQUIRE_AUTH=true` (the default) and no token is configured,
protected routes return HTTP 503 instead of serving unauthenticated traffic.
Health and readiness routes remain unauthenticated. Set
`ORCHESTRATE_REQUIRE_AUTH=false` only for local development. Use TLS and a
secret manager at the ingress.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `ORCHESTRATE_DATASET_DIR` | `dataset/` | Immutable release pack |
| `ORCHESTRATE_OUTPUT_PATH` | `output.csv` | CLI output path |
| `ORCHESTRATE_EVALUATION_DIR` | `code/evaluation/` | Run-report directory |
| `ORCHESTRATE_LLM_ENABLED` | `auto` | Enable provider calls when a key is configured |
| `ORCHESTRATE_LLM_PROVIDER` | `openai` | `openai`, `groq`, `gemini`/`google`, or `anthropic`/`claude` |
| `ORCHESTRATE_LLM_MODEL` | `gpt-4o-mini` | Provider model identifier |
| `ORCHESTRATE_API_KEY` | empty | Provider key; also accepts `OPENAI_API_KEY`, `GEMINI_API_KEY`, or `GOOGLE_API_KEY` |
| `ORCHESTRATE_LLM_BASE_URL` | empty | OpenAI-compatible provider endpoint |
| `ORCHESTRATE_LLM_TEMPERATURE` | `0` | Model sampling temperature |
| `ORCHESTRATE_LLM_RETRIES` | `2` | Provider request retry count; 429/5xx retry with backoff |
| `ORCHESTRATE_LLM_TIMEOUT` | `60` | Provider request timeout in seconds |
| `ORCHESTRATE_LLM_MIN_INTERVAL` | `0` | Minimum seconds between provider calls |
| `ORCHESTRATE_LLM_TPM` | `0` | Provider tokens-per-minute budget (`0` disables pacing) |
| `ORCHESTRATE_LLM_RPM` | `0` | Provider requests-per-minute budget (`0` disables pacing) |
| `ORCHESTRATE_LLM_EST_TOKENS` | `2000` | Conservative per-call token estimate used for pacing |
| `ORCHESTRATE_LLM_CACHE_DIR` | `.cache/llm/` | Local provider-response cache |
| `ORCHESTRATE_REQUIRE_AUTH` | `true` | Fail closed when no service token is configured |
| `ORCHESTRATE_SERVICE_TOKEN` | empty | HTTP bearer token for case and planning routes |
| `ORCHESTRATE_MAX_BATCH` | `500` | Maximum batch size |
| `ORCHESTRATE_LOG_LEVEL` | `INFO` | Application log level |
| `ORCHESTRATE_JSON_LOGS` | `true` | Structured JSON logs |

`/v1/meta` reports `agentic_with_guardrails` when the provider-backed agent is
active and `local_evidence_fallback` otherwise. Do not treat successful HTTP
status alone as proof that the agentic path ran; inspect this field and each
plan's `trace.agentic_decision.mode`.

## Evaluation and observability

The evaluator checks evidence provenance, cutoff use, metric values, comparison
structure, eligibility, limits, and budget reconciliation. The 37 worked
sample plans provide regression targets; hidden scored requests do not have
public gold labels, so full-run results are compliance checks rather than
accuracy claims.

The final full-run reports are:

- `evaluation/evaluation.md`: one evaluator verdict per scored case;
- `evaluation/agent_traces.jsonl`: one compact execution trace per scored case,
  including agent mode, tools, evidence sources, priorities, and fallbacks;
- `evaluation/usage_report.md`: provider/model calls, tokens, and estimated
  cost for that run;
- `evaluation/quality_metrics.md`: worked-sample quality and scored-run
  compliance metrics.

The worked examples are the only labeled reference, so quality is measured
there and not inferred from the 500 unlabeled requests. Current worked-example
results: 37/37 exact allocation sets, 59/59 exact amounts, $0.00 amount and
unallocated MAE, 100% metric/status/limit/creative agreement, and a 97.49%
evidence-source F1 (99.45% precision, 95.61% recall) after citing the eligible
scope and the delivery records behind each funded placement. The 500 scored
requests pass 500/500 independent evaluator checks. A live Groq smoke
validation exercised native tool calling on a six-case sample; the release
output stays on the deterministic planner because it already matches every
public worked plan and avoids provider-rate variance. Hosted inference should
be re-baselined against this regression set after any model or prompt change.

API responses include a typed execution trace with agents/tools invoked,
candidate evidence claims, agent mode, and the critic audit. Logs contain
request metadata and failure types, not prompts or credentials.

## Deployment

The container runs as a non-root user and expects the dataset to be mounted
read-only. Compose binds to `127.0.0.1:8080` by default; set
`ORCHESTRATE_BIND_HOST` and `ORCHESTRATE_HOST_PORT` only when the deployment
needs a different host binding. Require `ORCHESTRATE_SERVICE_TOKEN` or
equivalent ingress authentication before making routes reachable beyond the
local host. Use an ingress with TLS and a secret manager. Keep provider inference disabled until data-sharing terms are
approved. This repository is challenge-ready, not production-certified:
historical data is synthetic and the 37 worked examples are not a holdout. The
release `output.csv` is generated by the deterministic offline planner, which
matches all 37 worked plans exactly and passes 500/500 independent evaluator
checks. A live Groq smoke validation exercised the native tool loop on a
six-case sample; the provider's free-tier 8k tokens-per-minute cap prevents a
full 500-case live run. Set `ORCHESTRATE_LLM_TPM`, `ORCHESTRATE_LLM_RPM`, and
`ORCHESTRATE_LLM_MIN_INTERVAL` to the production tier's limits, then re-run the
full dataset before relying on hosted inference. The Docker image builds
locally and the container was checked for health, bearer enforcement,
fail-closed 503, and an end-to-end plan request. The Compose file forwards
the provider, model, base URL, timeout, retry, pacing, and sampling settings;
for Groq, provide `ORCHESTRATE_API_KEY`, `ORCHESTRATE_LLM_PROVIDER=groq`, and
the OpenAI-compatible base URL through the deployment secret/configuration
mechanism. Review
[architecture](docs/architecture.md),
[decision methodology](docs/decision_methodology.md),
[decision reference](docs/decision_reference.md),
[reproduction and evaluation](docs/reproduction_and_evaluation.md), and
[production governance](docs/production_governance.md) before deployment.

For challenge packaging and upload, follow the repository-root submission
instructions in the checkout; they are not part of this code archive. Keep
generated submission artifacts, provider caches, `.env`, and credentials out
of version control.
