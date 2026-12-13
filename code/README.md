# Campaign Evidence Agent

An evidence-grounded campaign planning agent for the December 2026 Orchestrate
challenge. It reconstructs the evidence available at each request's `as_of`
cutoff, recomputes the client's primary and secondary metrics, allocates only to
eligible and compliant placements, and emits the exact `output.csv` contract plus
an independent evaluation and usage report.

The same core runs as a reproducible batch job, a command-line tool, and a
container-ready HTTP service.

## Documentation

- [Architecture](docs/architecture.md): boundaries, request lifecycle, and
  failure handling.
- [Decision methodology](docs/decision_methodology.md): evidence rules, metric
  definitions, allocation logic, causal limits, and quality results.
- [Scoring, models, thresholds, and trade-offs](docs/scoring_and_tradeoffs.md):
  exact constants, evaluation tiers, deterministic vs optional-model behavior,
  API/Groq setup, and the scorecard.
- [Production and governance](docs/production_governance.md): deployment,
  objectives, observability, security, privacy, and runbook.
- [Research and interview guide](docs/research_and_interview_guide.md): the 2026
  research review, what was adopted or rejected, and a concise walkthrough.

## Architecture

```text
orchestrate/
  domain.py                 requests, evidence, metrics, plans
  ports.py                  narrow application ports (DIP + ISP)
  application/
    service.py              plan / batch / evaluate / case use-cases
    validation.py           request and plan invariants
  infrastructure/
    container.py            the only composition root
    dataset.py              release-pack integrity and content fingerprint
    logging.py              JSON / text logs with request correlation
  interfaces/
    cli.py                  batch, sample, and quality runner
    api.py                  FastAPI transport, auth, health, readiness
  pipeline.py               port-injected orchestration (no concrete adapters)
  evidence.py               eligible scopes, caps, spend, outcomes, limits
  metrics.py                temporal snapshots and metric formulas
  allocator.py              allocation policy + strategies (evidence-first)
  comparisons.py            completed A/B reconstruction and proposed tests
  creative.py               grounded creative recommendations
  evaluator.py              independent verification of every scored plan
  quality.py                sample-gold precision/recall/F1 + run quality report
  decision_audit.py         audit-only intervals, evidence grades, risk flags
```

The scoring-critical path is deliberately deterministic. A model sits behind
`ports.ModelGateway`; it may enrich image descriptions and rewrite creative prose
after the deterministic ad, element, reference, source ID, and numbers are fixed.
A rewrite is rejected if it introduces an unknown ad ID, a number not present in
the input, a mismatched surface, or an unbalanced quotation. The model cannot
change eligibility, caps, metric values, or budget allocation.

The submitted CSV was generated with Groq `openai/gpt-oss-20b`. That run made 110
successful text calls and 87,419 total tokens; 30 creative recommendations
passed validation and the rest kept deterministic wording. Without a key, the
same scored numbers and labels are produced with deterministic prose. We do not
use a multi-agent workflow framework here because the task is a bounded,
single-request pipeline; adding durable workflow or agent orchestration would
increase operational and latency cost without improving the decision.

## Requirements

- Python 3.11 or newer (validated on 3.14).
- The planning core and CLI use only the standard library.
- The HTTP service uses FastAPI, Pydantic, and Uvicorn.
- Tests use pytest and httpx; linting uses ruff.

For a clean machine, install the complete dependency set and run the solution:

```powershell
python -m pip install -r code/requirements.txt
python code/main.py --no-llm --quality
```

`code/requirements-api.txt` is the minimal API-only set, and
`code/requirements-dev.txt` installs the package in editable mode with the
test and lint tools.

## Reproduce the submitted CSV

Run from the repository root (the folder that contains `dataset/`). The
submitted run used Groq for validated creative prose:

If you extracted `code.zip` directly, run `python main.py` from the extracted
root and point `ORCHESTRATE_DATASET_DIR` at the supplied `dataset/` directory.
When the files live under a repository `code/` directory, use
`python code/main.py` as shown below.

```powershell
$env:ORCHESTRATE_LLM_ENABLED = "auto"
$env:ORCHESTRATE_LLM_PROVIDER = "groq"
$env:ORCHESTRATE_API_KEY = "<your-groq-key>"
$env:ORCHESTRATE_LLM_BASE_URL = "https://api.groq.com/openai/v1"
$env:ORCHESTRATE_LLM_MODEL = "openai/gpt-oss-20b"
python code/main.py --quality
```

This writes `output.csv` and regenerates `code/evaluation/evaluation.md`,
`code/evaluation/usage_report.md`, and `code/evaluation/quality_metrics.md`.
It uses one plan per scored request. Model calls are cached and metered; a
provider failure, rate limit, or failed validation falls back to deterministic
prose.

For a fully offline reproduction with no key or network call:

```powershell
python code/main.py --no-llm --quality
```

The offline run produces the same allocations, metric values, comparisons,
evidence source IDs, and creative element labels. Only creative prose differs.

Other useful commands:

```powershell
python code/main.py --check                         # dataset fingerprint + counts
python code/main.py --input sample --limit 5        # smoke test
python code/main.py --input sample --quality        # all 37 worked samples + metrics
python -m pytest code/tests -q                      # regression + production tests
```

`--limit` skips the scored evaluator and usage report so partial runs cannot
overwrite final reports. Use `--out` to write to a different CSV.

## HTTP service

Start locally:

```powershell
$env:PYTHONPATH = "code"
uvicorn orchestrate.interfaces.api:create_app --factory --port 8080
```

Or use the compatibility module:

```powershell
python -m uvicorn server:app --app-dir code --port 8080
```

Key endpoints:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/healthz` | liveness |
| `GET` | `/readyz` | dataset readiness, counts, content fingerprint |
| `GET` | `/v1/meta` | version, model state, dataset fingerprint, batch limit |
| `GET` | `/v1/cases` | scored case IDs |
| `GET` | `/v1/cases/{case_id}` | request context and campaign brief |
| `POST` | `/v1/plans` | one plan from a stored `case_id` |
| `POST` | `/v1/plans/batch` | up to `ORCHESTRATE_MAX_BATCH` stored cases |

Example:

```powershell
$body = @{ case_id = "case_01" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8080/v1/plans `
  -ContentType "application/json" -Body $body
```

Scenario planning uses the stored case as the evidence base and lets the caller
override only decision inputs:

```json
{
  "case_id": "case_01",
  "budget_usd": 300,
  "as_of": "2026-12-10",
  "question": "Which ads should I fund before the deadline?"
}
```

A `case_id` is required because it keys the campaign, eligible scopes, and
reports. Unknown cases return `404`; invalid requests return `422`; each batch
row is isolated so one bad case cannot hide the rest.

Set `ORCHESTRATE_SERVICE_TOKEN` to require `Authorization: Bearer <token>` on
case and plan routes. Secrets are never written to logs or reports.

## Docker

```powershell
docker build -t orchestrate-campaign-planner:1.0.0 .
docker run --rm -p 8080:8080 orchestrate-campaign-planner:1.0.0
```

Or use Compose, which mounts the dataset read-only and keeps the root filesystem
read-only:

```powershell
docker compose up --build
```

The image runs as a non-root user, exposes port 8080, has a health check, and
defaults to one Uvicorn worker because the dataset is an immutable in-memory
snapshot. Scale horizontally behind a load balancer if needed.

## Configuration

All settings have safe defaults; environment overrides are optional.

| Variable | Default | Meaning |
| --- | --- | --- |
| `ORCHESTRATE_DATASET_DIR` | `dataset/` | release pack location |
| `ORCHESTRATE_OUTPUT_PATH` | `output.csv` | CLI output path |
| `ORCHESTRATE_EVALUATION_DIR` | `code/evaluation/` | report directory |
| `ORCHESTRATE_SERVICE_TOKEN` | empty | optional HTTP bearer token |
| `ORCHESTRATE_MAX_BATCH` | `500` | API/CLI batch ceiling |
| `ORCHESTRATE_LOG_LEVEL` | `INFO` | log threshold |
| `ORCHESTRATE_JSON_LOGS` | `true` | JSON logs vs text |
| `ORCHESTRATE_LLM_ENABLED` | `auto` | enable model enrichment when a key is present |
| `ORCHESTRATE_LLM_PROVIDER` | `openai` | optional provider name; `groq` uses the OpenAI-compatible path |
| `ORCHESTRATE_LLM_MODEL` | `gpt-4o-mini` | optional provider model |
| `ORCHESTRATE_API_KEY` | empty | optional model provider key; not required for numbers |
| `ORCHESTRATE_LLM_BASE_URL` | empty | optional OpenAI-compatible endpoint |
| `ORCHESTRATE_LLM_CACHE_DIR` | `.cache/llm` | provider response cache |

The submitted run used provider `groq`, model `openai/gpt-oss-20b`, and the Groq
OpenAI-compatible base URL shown above; its key is not included. Use `--no-llm`
to force the local path. A model never changes allocation, caps, metric values,
or creative element labels.

See `.env.example` at the repository root. Never commit a real `.env`.

## How decisions are made

1. **Evidence** (`evidence.py`): eligible scopes, campaign ads, deliveries on or
   before `as_of`, qualifying outcomes, secondary rates, and the effective spend
   cap (scope cap or the latest approved ad limit).
2. **Metrics** (`metrics.py`): per placement, the latest reported snapshot before
   the cutoff. A metric is confirmed only when its result window has settled;
   the secondary value is numerator/denominator and is compared with the client's
   operator and limit.
3. **Allocation** (`allocator.py`): greedy fill by efficiency for cost per
   outcome and confirmed-outcome objectives; a reservation-aware full-budget pick
   when the request carries a per-unit incentive cost. Only compliant candidates
   are funded; leftover budget is reported as unallocated.
4. **Comparisons** (`comparisons.py`): completed tests are reconstructed from
   their arms and delivery records at the cutoff. A pooled arm lists every
   delivery ID. Proposed tests state arms, the varied element, held-fixed
   factors, a decision rule, and estimated cost / budget fit when the request
   quotes prices.
5. **Creative** (`creative.py`): a recommendation is emitted only when the
   question asks for a creative change. The focused ad matches the requested
   surface (video opening, image, copy, or delivery message), with cited segment
   timestamps or copy.
6. **Audit** (`decision_audit.py`): the API plan trace records evidence grades,
   secondary-rate intervals, support counts, cap headroom, and risk flags. This
   metadata never changes the CSV allocation.

## Quality metrics

`quality.py` uses the 37 worked sample plans as supervised ground truth. It is
intentionally not a single-label accuracy exercise:

- **Primary supervised metric:** micro-F1 over funded `(case_id, ad_id,
  scope_id)` placements, with funded-vs-unfunded candidate accuracy also shown.
- **Exactness:** exact allocation-set match, exact allocation amounts, exact
  unallocated budget, and budget-reconciliation rate.
- **Decision quality:** placement-key F1 plus primary/secondary status, value,
  and secondary-limit flag accuracy.
- **Narrative coverage:** completed-comparison ID F1, creative target-ad and
  element F1, and evidence-source P/R/F1.
- **Full-run compliance:** 500/500 contract-valid plans, budget reconciliation,
  and independent evaluator pass rate.

The scored requests have no public gold labels. The report therefore never calls
full-run agreement “accuracy”; it reports contract, budget, eligibility/cap, and
evaluator compliance instead.

## How the evaluator reviews decisions

`evaluator.py` does not trust the plan. It reloads eligibility, caps, outcomes,
and secondary rates from the SQLite sources and checks every row for three things:

- **Evidence**: allocations name a campaign ad and a case-eligible scope;
  evidence references are present and well-formed.
- **Reasoning**: reported metric statuses and values match the independent
  recomputation; analyzed comparisons name their arms and a comparison id.
- **Decision**: scope caps, client budget (`allocations + unallocated ==
  budget`), and the secondary limit are respected.

The application layer also validates every request and plan before it reaches
the CSV writer. Output writes are atomic (temp file, fsync, replace), so a crash
cannot leave a partial submission.

## Determinism and cost

All scoring-critical decisions depend only on the supplied files and `as_of`.
Without a provider key the run makes zero hosted model calls and costs zero; the
usage report records that state. The submitted Groq run made 110 successful
calls, used 65,206 input and 22,213 output tokens, and reported $0.000000 because
the model identifier is not in the local price table; treat that as provider list
price, not a claim of free inference. Creative prose can vary across provider
responses. Allocations, amounts, metric values, comparisons, evidence source
IDs, and creative element labels are stable. Use `--no-llm` for a fully
deterministic transcript.

## Tests

```powershell
python -m pytest code/tests -q
```

The suite locks all 37 worked sample allocations, unallocated budgets, and
decision metrics, and adds checks for:

- comparison attribution and pooled delivery references;
- reservation and explicit-contribution behavior;
- request/plan validation, batch failure isolation, and case-read use-cases;
- atomic CSV writing and release-pack readiness;
- quality-metric definitions and report generation;
- HTTP health, case, plan, scenario, batch, auth, and error behavior.

## Submission

The submitted run command is:

```powershell
python code/main.py --quality
```

with the Groq variables above. The offline fallback is:

```powershell
python code/main.py --no-llm --quality
```

Then package `code/` according to `SUBMISSION.md`, including
`evaluation/evaluation.md`, `evaluation/usage_report.md`,
`evaluation/quality_metrics.md`, and the scored agent traces. Do not hand-edit
`output.csv`; regenerate it from the solution. The submitted CSV is 1,532,133
bytes with SHA-256
`F7FCF91F29C4D34022F0558D15B1032FEE0C90C3452317DC588E84B3327B92B5`.
