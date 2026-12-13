# Implementation and Release Verification

**Release run:** 2026-12-13T06:53:16Z
**Runtime:** Python CLI and FastAPI recommendation service.

## Delivered

- Bounded evidence-investigation agent with four request-scoped read-only
  tools, a maximum of three tool calls, and a final structured response.
- Priorities and deferrals require 1-5 source IDs retrieved for the exact
  inspected ad/scope pair; accepted priority provenance is retained in traces.
- Local evidence, metrics, and allocation layers enforce `as_of`, client
  eligibility, confirmed primary outcomes, the secondary limit, spend caps,
  cent-level allocation, and budget reconciliation.
- Model priorities can influence candidate order but cannot set amounts;
  traces distinguish a `priority_constrained` result from the
  `exact_continuous` no-priority historical-efficiency order.
- Corrected primary comparison confidence-interval direction to match the
  reported arm-B-minus-arm-A effect.
- Result-date proposals now distinguish known reporting windows from unknown
  future delivery duration; a date is not called feasible unless the available
  evidence supports the complete timeline.
- Independent evidence grounding, blocking decision critic, and raw-source
  evaluator; public worked examples are labeled as regressions, not holdout
  evaluation.
- Standalone decision, formula, reproducibility, evaluation, and governance
  documentation.

## Verification commands and results

Commands were run from the repository root:

```powershell
python -m pytest code/tests -q
python -m ruff check code
python code/main.py --check
python code/main.py --no-llm --quality
```

Results:

- Tests: **75 passed**, one Starlette `httpx` deprecation warning, in 39.09
  seconds.
- Ruff: **All checks passed**.
- Readiness: `ready=True`; 500 scored requests, 37 sample requests, 1,239
  scopes, 221 ads, 2,155 deliveries, and 98 comparisons loaded.
- Full run: **500 plans written**, zero row errors; **500/500** independent
  evaluator passes; **500/500** unique case IDs and budget reconciliations.
- Run totals: 597 allocations, 1,107 decision-metric records, 210 creative
  recommendations, 222 comparisons, and 3,578 evidence references.
- Dollars across requests: `$70,136.00` requested, `$63,730.00` allocated,
  `$6,406.00` left unallocated.
- Worked-example regression: exact allocation set for **37/37** examples,
  exact amount for **59/59** matching allocations, exact unallocated amount
  for **37/37** examples, and full agreement on compared primary and secondary
  statuses/values. These are public examples used during development, not a
  holdout.
- The final usage report records **0 hosted calls, 0 tokens, and `$0` provider
  cost** for this full run. Agentic behavior was tested with mock responses.

The 500/500 result is compliance against implemented checks, not hidden-label
accuracy, provider quality, or business lift. The sample regression is not a
generalization estimate. The current output was generated with
`--no-llm`; no Groq request was made for this release.

## Remaining deployment gates

- Synthetic challenge data cannot validate live-client performance.
- There is no prospective causal spend-response evaluation or controlled
  production pilot.
- Semantic truth of generated creative prose cannot be guaranteed by
  structural/provenance checks; retain human review.
- Hosted-model quality, latency, cost, retention, and data-processing terms
  have not been evaluated for production.
- The Docker CLI was present but its Desktop daemon endpoint was unavailable;
  `docker compose config --quiet` passed but a container image build was not
  run. Build and test the image in the target CI environment.
- Keep human approval mandatory; do not connect this recommendation service
  directly to media-buying execution.
