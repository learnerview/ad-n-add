# Campaign Evidence Agent

An evidence-grounded campaign planning agent for the December 2026 Orchestrate
challenge. It reconstructs the evidence available at each request's `as_of`
cutoff, recomputes the client's primary and secondary metrics, allocates only to
eligible and compliant placements, and emits the exact `output.csv` contract plus
an independent evaluation and usage report.

The same core runs as a reproducible batch job, a command-line tool, and a
container-ready HTTP service.

## Architecture

```text
orchestrate/
  domain.py                 immutable requests, evidence, metrics, plans
  ports.py                  narrow application ports (DIP)
  application/
    service.py              plan / batch / evaluate use-cases
    validation.py           request and plan invariants
  infrastructure/
    container.py            the only composition root
    dataset.py              release-pack integrity and content fingerprint
    logging.py              JSON / text logs with request correlation
  interfaces/
    cli.py                  batch and sample runner
    api.py                  FastAPI transport, auth, health, readiness
  evidence.py               eligible scopes, caps, spend, outcomes, limits
  metrics.py                temporal snapshots and metric formulas
  allocator.py              allocation strategies (evidence-first)
  comparisons.py            completed A/B reconstruction and proposed tests
  creative.py               grounded creative recommendations
  evaluator.py              independent verification of every scored plan
```

The scoring-critical path is deliberately deterministic. A model is optional
and sits behind `ports.ModelGateway`; it may enrich image/creative descriptions
but cannot change eligibility, caps, metric values, or budget allocation.
That choice keeps plans reproducible and auditable while still leaving a clean
extension point for a hosted text/vision model. We do not use a multi-agent
workflow framework here because the task is a bounded, single-request pipeline;
adding durable workflow or agent orchestration would increase operational and
latency cost without improving the decision.

## Requirements

- Python 3.11 or newer (validated on 3.14).
- The planning core uses only the standard library.
- The HTTP service uses FastAPI, Pydantic, and Uvicorn.

```powershell
python -m pip install -r code/requirements-api.txt   # API only
python -m pip install -r code/requirements-dev.txt   # API + tests
```

## Reproduce the submitted CSV

Run from the repository root (the folder that contains `dataset/`):

```powershell
python code/main.py --no-llm
```

This writes `output.csv` at the repository root and regenerates
`code/evaluation/evaluation.md` and `code/evaluation/usage_report.md`.
It uses one deterministic plan per scored request.

Other useful commands:

```powershell
python code/main.py --check                         # dataset fingerprint + counts
python code/main.py --input sample --limit 5        # smoke test
python code/main.py --input sample                  # all 37 worked samples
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
| `ORCHESTRATE_LLM_ENABLED` | `auto` | enable optional model helper |
| `ORCHESTRATE_API_KEY` | empty | model provider key |
| `ORCHESTRATE_LLM_CACHE_DIR` | `.cache/llm` | provider response cache |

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
usage report records that state. With a key, model calls are cached and metered,
and any provider failure falls back to the deterministic path.

## Tests

```powershell
python -m pytest code/tests -q
```

The suite locks all 37 worked sample allocations, unallocated budgets, and
decision metrics, and adds checks for:

- comparison attribution and pooled delivery references;
- reservation and explicit-contribution behavior;
- request/plan validation and batch failure isolation;
- atomic CSV writing and release-pack readiness;
- HTTP health, plan, scenario, batch, and error behavior.

## Submission

The scored run is:

```powershell
python code/main.py --no-llm
```

Then package `code/` according to `SUBMISSION.md`, including
`evaluation/evaluation.md`, `evaluation/usage_report.md`, and the scored agent
traces. Do not hand-edit `output.csv`; regenerate it from the solution.
