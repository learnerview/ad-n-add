# Production governance

## Deployment model

The service recommends campaign plans through a CLI or HTTP API. The agent has
bounded, read-only evidence tools; it cannot alter the release pack, run
arbitrary code, connect to a media-buying platform, or spend funds. A human
owner must review and approve any real-world campaign action.

The API is stateless after startup and loads an immutable dataset snapshot.
Mount production data read-only, run as non-root, terminate TLS at an ingress,
and scale horizontally behind a load balancer. Verify `/readyz` and record the
dataset fingerprint before routing traffic.

The supplied Compose configuration binds to `127.0.0.1:8080` by default and
passes provider/model/base-URL settings into the service. Exposing a different
bind address must be an explicit deployment decision. Authentication fails
closed: with `ORCHESTRATE_REQUIRE_AUTH=true` (the default), protected routes
return HTTP 503 until `ORCHESTRATE_SERVICE_TOKEN` is set. Enforce equivalent
authentication at the ingress as well before any case or planning endpoint can
be reached remotely.

## Model configuration and data sharing

Hosted inference is enabled when `ORCHESTRATE_LLM_ENABLED=auto` and a provider
key exists, unless explicitly disabled. The model sees the question, business
limits, candidate metrics, and only the evidence requested through its tools.
Creative copy and media may also be sent when the corresponding feature uses
the hosted gateway.

Before enabling a provider in production:

- approve the provider's data-processing and retention terms;
- minimize or redact customer and personally identifiable information;
- use a secret manager and rotate provider keys independently from the API
  bearer token;
- configure cache storage according to retention and encryption policy;
- prevent `.env`, caches, prompts, and provider responses from entering source
  control, logs, or submission archives.

The runtime does not log prompts or authorization headers. Provider failure
logs contain provider/model identifiers and error classes only.

## Agent boundary and controls

The agent can call only four local, read-only tools and at most three times per
decision. OpenAI-compatible providers use native tool/function calling; other
gateways use a strict JSON action protocol. Tool arguments must match an
allowlisted schema and known request records. Provider responses are
size-limited and parsed as JSON. Candidate priorities and deferrals must refer
to the current request's verified, fundable inventory. Each deferral must cite
a report or limit ID retrieved for that exact placement during tool use.

Every priority and deferral must cite 1-5 report/limit IDs retrieved for that
exact ad/scope during the current decision. The trace retains this mapping.
The agent cannot set allocation amounts. Local application logic enforces
budget reconciliation, eligibility, approved caps, primary confirmation, and
secondary limits. A deterministic critic blocks contradictory plans, and the
independent evaluator checks source records again. These guards check
structure, provenance, and arithmetic; they do not prove semantic truth of
every generated natural-language sentence. Never remove these checks to
increase model autonomy.

Treat all data returned from campaign briefs, ad copy, and media descriptions
as untrusted content. The system prompt directs the model to ignore embedded
instructions; tool isolation and output validation are the primary controls,
not prompt wording alone.

## Modes and operational signals

`GET /v1/meta` reports `agentic_with_guardrails` or
`local_evidence_fallback`. A response is not evidence that the agentic path
ran: verify `trace.agentic_decision.mode`, `model_calls`, tool names, and any
fallback reason. Alert on repeated local fallbacks, provider errors, invalid
agent output, critic failures, and evaluation regressions.

Measure:

- response latency and provider-call count;
- input/output tokens, estimated cost, cache hits, and provider failures;
- agentic vs fallback plan proportions;
- eligible candidate coverage and deferred/unallocated budget;
- critic issues and independent evaluator results;
- outcomes after deployment, including experiment results and business value.

Do not treat the current challenge's evaluator pass rate as a production
business KPI. Establish a controlled rollout and monitor realized outcomes
against the client's primary and secondary measures.

## Provider rate limits and retries

Hosted providers enforce per-minute token and request budgets. Configure
`ORCHESTRATE_LLM_TPM`, `ORCHESTRATE_LLM_RPM`, `ORCHESTRATE_LLM_MIN_INTERVAL`,
and `ORCHESTRATE_LLM_EST_TOKENS` to the production tier so the client paces
calls before reaching the limit. On HTTP 429 the client waits for
`Retry-After` (or a parsed retry hint), applies exponential backoff, and then
retries; deterministic 4xx responses are never replayed. Exhausted retries,
timeouts, malformed responses, or oversized responses produce an explicit
local-evidence fallback with a trace reason. A free-tier 8k TPM budget cannot
sustain a 500-case live run; use a tier sized for the batch or run offline.

## Failure handling

| Condition | Behavior |
| --- | --- |
| Missing/incomplete release pack | Startup/readiness fails |
| Unknown case | HTTP 404 |
| Invalid request or scenario | HTTP 422 |
| Auth required but no service token | HTTP 503 on protected routes |
| Provider HTTP 429 | Paced/retried with Retry-After and backoff, then fallback |
| Provider unavailable or invalid agent response | Explicit local evidence fallback; trace records reason |
| One invalid row in a batch | Other rows continue; error is returned for the failed row |
| Planner exception | Batch fallback, when enabled, leaves the full valid budget unallocated |
| Output write failure | Temporary output is removed; prior file is not replaced |

Do not silently label fallback recommendations as model-generated. For
high-impact production decisions, consider failing closed (no recommendation)
instead of allowing local fallback; configure this policy explicitly for the
deployment rather than changing the financial guardrails.

## Security and privacy

- Protect case and plan routes with `ORCHESTRATE_SERVICE_TOKEN`.
- Authentication fails closed by default: protected routes return HTTP 503 when
  `ORCHESTRATE_REQUIRE_AUTH=true` and no token is configured. Set
  `ORCHESTRATE_REQUIRE_AUTH=false` only for local development, and still
  enforce equivalent authentication at the ingress.
- Keep health/readiness endpoints on private networks or protect them at the
  ingress.
- Restrict filesystem access; keep the dataset read-only.
- Keep secrets out of logs, traces, prompts, reports, and archives.
- Apply retention controls to the local response cache.
- Use de-identified or aggregated measurement data where possible.
- Do not infer sensitive traits or use them as targeting recommendations.

See the repository-root `Dockerfile` and `compose.yaml` for the supplied
container hardening defaults.
