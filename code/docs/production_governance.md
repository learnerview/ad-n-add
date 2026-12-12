# Production and governance guide

## Deployment shape

The service has three interfaces over one core:

| Interface | Use |
| --- | --- |
| CLI batch | Reprocessing the scored requests and regenerating reports. |
| HTTP API | Case inspection, single planning, scenario overrides, and batch planning. |
| Container image | Repeatable deployment with a read-only dataset mount. |

The image runs as non-root, exposes port 8080, and defaults to one Uvicorn
worker because the release pack is loaded into an immutable in-memory snapshot.
Scale horizontally behind a load balancer rather than sharing mutable state.

```powershell
docker build -t orchestrate-campaign-planner:1.0.0 .
docker run --rm -p 8080:8080 -v "${PWD}/dataset:/app/dataset:ro" `
  orchestrate-campaign-planner:1.0.0
```

Compose adds a read-only root filesystem and a temporary writable `/tmp`:

```powershell
docker compose up --build
```

## Configuration

All settings have safe defaults. Secrets come from the environment, never from
the repository.

| Variable | Default | Notes |
| --- | --- | --- |
| `ORCHESTRATE_DATASET_DIR` | `dataset/` | Release-pack location. |
| `ORCHESTRATE_OUTPUT_PATH` | `output.csv` | CLI output. |
| `ORCHESTRATE_EVALUATION_DIR` | `code/evaluation/` | Report location. |
| `ORCHESTRATE_SERVICE_TOKEN` | empty | Optional bearer token for case/plan routes. |
| `ORCHESTRATE_MAX_BATCH` | `500` | API/CLI batch ceiling. |
| `ORCHESTRATE_LOG_LEVEL` | `INFO` | Structured log threshold. |
| `ORCHESTRATE_JSON_LOGS` | `true` | JSON logs by default. |
| `ORCHESTRATE_LLM_ENABLED` | `auto` | Enables only when a key is present. |
| `ORCHESTRATE_LLM_PROVIDER` | `openai` | Optional provider; `groq` uses the OpenAI-compatible path. |
| `ORCHESTRATE_LLM_MODEL` | `gpt-4o-mini` | Optional provider model; the submitted run used `openai/gpt-oss-20b`. |
| `ORCHESTRATE_API_KEY` | empty | Optional provider key; never logged; not required for scored numbers. |
| `ORCHESTRATE_LLM_BASE_URL` | empty | Optional OpenAI-compatible endpoint, including Groq. |
| `ORCHESTRATE_LLM_CACHE_DIR` | `.cache/llm` | Provider response cache. |

Production secret handling:

- inject the key at runtime;
- do not bake it into the image;
- do not commit `.env`;
- rotate the service token independently of provider keys;
- keep the dataset mount read-only.

## Service objectives

Suggested starting objectives, not measured production history:

| Objective | Target |
| --- | --- |
| Readiness | `/readyz` returns 200 before traffic is routed. |
| Plan latency (p95) | Under 250 ms for a single stored case on the supplied data. |
| Batch error rate | Less than 0.5% after input validation. |
| Contract validity | 100% of emitted plans. |
| Budget reconciliation | 100% of emitted plans. |
| Independent evaluator pass | 100% for the scored release. |
| Hosted model cost | $0 in deterministic mode; the submitted Groq run reported 110 calls, 87,419 tokens, and $0.000000 at unknown-model list price. |

The service is stateless after startup. A restart reloads and fingerprints the
release pack.

## Observability

Each HTTP request gets an `x-request-id` and emits method, path, status, and
duration. JSON logs are the default so a collector can index them.

Useful signals:

- `/readyz`: dataset readiness, missing assets, SHA-256 fingerprint, counts;
- `/v1/meta`: version, deterministic flag, model state, fingerprint, batch limit;
- plan `trace["audit"]`: evidence grades, intervals, support counts, risk flags;
- evaluator report: one verdict per scored case;
- quality report: sample-gold metrics and full-run compliance;
- usage report: model calls, tokens, and cost.

Do not log raw API keys, authorization headers, or customer data. The current
logs contain request metadata, not prompt contents.

## Failure modes

| Failure | Behavior |
| --- | --- |
| Dataset missing or incomplete | Container refuses to start; `/readyz` is not green. |
| Unknown case ID | HTTP 404. |
| Invalid override | HTTP 422. |
| One bad batch row | Isolated; other rows continue. |
| Planner exception in batch | Fallback plan leaves budget unallocated. |
| Provider timeout or error | Deterministic fallback; request still succeeds. |
| CSV write failure | Temporary file removed; previous file preserved. |
| Missing service token in a protected deployment | Case and plan routes return 401. |

Fallback plans are intentionally conservative. Leaving money unallocated is safer
than emitting unsupported spend.

## Security

### Identity and access

- Protect case and plan routes with `ORCHESTRATE_SERVICE_TOKEN` when exposed.
- Terminate TLS at the ingress.
- Keep health and readiness endpoints unauthenticated only on a private network.
- Use least-privilege credentials for the dataset mount and any model provider.

### Container hardening

- non-root UID 10001;
- read-only root filesystem in Compose;
- read-only dataset mount;
- one worker because the snapshot is immutable;
- no shell-required runtime dependencies.

### Model boundary

- A model cannot alter eligibility, caps, metric formulas, or allocation.
- A model may rewrite creative `proposed_change` and `reason` text only after the
  deterministic ad, element, reference, and source ID are fixed.
- Model prose is rejected if it introduces an unknown ad ID, an ungrounded
  number, a URL, or excessive length.
- Provider responses are cached and metered.
- Prompt text must not include secrets.
- Treat model output as untrusted text; do not execute it.
- If a model is enabled, add prompt-injection tests for creative descriptions.

### Dependency and supply chain

- Planning core uses only the Python standard library.
- API dependencies are pinned by requirement manifests.
- Keep the image rebuilt from a clean base and scan it before release.
- Never commit real `.env` files, private keys, or provider tokens.

## Privacy and responsible AI

The supplied dataset is used locally. The default path sends nothing to a third
party. If a hosted model is enabled, only the requested creative or question text
should leave the boundary, and the provider's retention terms must be reviewed.

Privacy principles for production use:

- minimize personal data in prompts and logs;
- use aggregate or de-identified measurement data;
- prefer privacy-safe clean rooms for cross-party matching;
- document retention and deletion;
- do not infer sensitive attributes;
- keep a human owner for spend decisions.

## AI risk management

This solution maps to the NIST AI Risk Management Framework and the OWASP Top 10
for Agentic Applications in four practical ways:

| Risk area | Control in this solution |
| --- | --- |
| Unsupported action | Deterministic evidence checks, caps, and budget reconciliation. |
| Measurement error | Cutoff filtering, settled-window checks, independent recomputation. |
| Overclaiming | Explicit "observational, not causal" language and audit intervals. |
| Unsafe tool/model output | Optional model cannot change numbers; failures fall back. |
| Excess agency | No autonomous spend, no shell, no write access beyond reports. |
| Sensitive data exposure | No hosted calls by default; secrets excluded from logs and archives. |
| Poor observability | Request IDs, structured logs, readiness fingerprint, audit trace. |
| Silent degradation | Fallback plans are explicit and leave budget unallocated. |

Human oversight remains required before real money moves. The system recommends;
the client decides.

## Runbook

### Start

1. Confirm the release pack is present and unchanged.
2. Start the container or API process.
3. Check `/readyz` for `status=ready`.
4. Record the dataset fingerprint from `/v1/meta`.

### Reproduce a scored run

Submitted model-backed path (Groq key supplied at runtime):

```powershell
python code/main.py --quality
```

Fully offline fallback:

```powershell
python code/main.py --no-llm --quality
```

Check:

- 500 plans written;
- evaluator 500/500;
- submitted output SHA-256
  `F7FCF91F29C4D34022F0558D15B1032FEE0C90C3452317DC588E84B3327B92B5`;
- quality report shows 100% contract and budget reconciliation;
- usage report shows the model calls and tokens, or zero for `--no-llm`.

### Investigate a plan

1. Fetch the case view.
2. Request the plan and inspect `trace.audit`.
3. Review risk flags and interval width.
4. Compare the evaluator verdict and evidence references.
5. If a metric is pending, do not treat the placement as confirmed.

### Incident

- **Bad release pack:** stop traffic, restore the prior fingerprint, rerun readiness.
- **Unexpected budget breach:** block writes, run the evaluator, inspect the cap
  path, and do not hand-edit output.
- **Provider outage:** keep deterministic mode; no allocation depends on the model.
- **Credential exposure:** revoke and rotate the token/key, then rebuild and
  redeploy without the leaked value.

## Verification checklist

```powershell
python -m ruff check code
python -m pytest code/tests -q
python code/main.py --quality
docker compose config
```

Expected current state:

- 29 tests pass;
- Ruff passes;
- 500/500 plans contract-valid;
- 500/500 budget reconciliations;
- 500/500 evaluator passes;
- sample-funded placement F1 100%;
- no dataset, cache, or secret files in the submission archive.
