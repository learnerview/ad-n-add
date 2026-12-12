# Architecture

## Purpose

This service turns one marketing request into one auditable allocation plan. It
reads the supplied release pack, reconstructs the evidence available at the
request's `as_of` cutoff, selects eligible placements, protects the client's
secondary metric, and writes the exact `output.csv` contract.

The design target is not "the most elaborate agent". It is a decision system
that a reviewer can reproduce, challenge, and operate:

- deterministic by default;
- explicit about missing or unsettled evidence;
- unable to spend outside a client budget or approved cap;
- independently evaluable;
- safe to run without a hosted model.

## System context

```text
CSV requests ──► CLI / HTTP transport ──► PlanningService
                                             │
                                             ▼
                         port-injected AgentPipeline
          ┌──────────────┬──────────────┬──────────────┐
          ▼              ▼              ▼              ▼
     IntentParser   EvidenceBuilder   Allocator   Creative/Comparison/Refs
          │              │              │              │
          └──────────────┴──────┬───────┴──────────────┘
                                ▼
                           DataStore ports
                                │
                                ▼
              SQLite reports + campaign briefs + media
                                │
                                ▼
                     Plan + audit trace + evaluator
```

The evaluator is deliberately outside the planning path. It reloads the source
records and recomputes eligibility, caps, outcomes, and secondary rates without
trusting the plan's numbers.

## Component map

| Component | Responsibility |
| --- | --- |
| `code/orchestrate/domain.py` | Immutable request, scope, delivery, metric, candidate, allocation, and plan values. |
| `code/orchestrate/ports.py` | Narrow protocols for the catalog, model, allocation policy, and plan builders. |
| `code/orchestrate/pipeline.py` | Fixed orchestration order; no concrete database or transport dependency. |
| `code/orchestrate/evidence.py` | Eligible scopes, campaign ads, cutoff deliveries, effective caps, and candidate evidence. |
| `code/orchestrate/metrics.py` | Single source of truth for confirmation status and metric formulas. |
| `code/orchestrate/allocator.py` | Greedy and reservation strategies plus the replaceable allocation policy. |
| `code/orchestrate/comparisons.py` | Completed A/B reconstruction and proposed test design. |
| `code/orchestrate/creative.py` | Grounded keep/edit/test recommendations with timestamp or copy references. |
| `code/orchestrate/refs.py` | Claim-scoped evidence-reference assembly for every supported claim. |
| `code/orchestrate/grounding.py` | Hard pre-emit check for funded support, cap citations, creative sources, and comparison IDs. |
| `code/orchestrate/rationale.py` | Short client-facing explanation of the plan and unallocated budget. |
| `code/orchestrate/decision_audit.py` | Audit-only evidence grades, intervals, support counts, and risk flags. |
| `code/orchestrate/evaluator.py` | Independent per-case verdicts and aggregate report. |
| `code/orchestrate/quality.py` | Worked-sample supervision metrics and full-run compliance summary. |
| `code/orchestrate/application/service.py` | Plan, batch, case-read, and evaluation use cases. |
| `code/orchestrate/infrastructure/container.py` | The only composition root. |
| `code/orchestrate/interfaces/cli.py` | Batch/sample/check entry point. |
| `code/orchestrate/interfaces/api.py` | Thin FastAPI transport, auth, health, and readiness. |

## Request lifecycle

1. **Validate the request.** `PlanningService.plan` checks IDs, dates, budget,
   secondary operator, and metric names before any planning begins.
2. **Parse intent.** The parser decides whether the question asks for a creative
   recommendation, a proposed test, or reservation-style net-value planning.
   Heuristics are the offline baseline; an optional model may enrich wording but
   cannot change eligibility or amounts.
3. **Build evidence.** The builder takes eligible scopes for the case, campaign
   ads, and deliveries on or before `as_of`. It computes spend, qualifying
   outcomes, secondary rates, and the effective spend cap.
4. **Select a strategy.** `DefaultAllocationPolicy` chooses greedy allocation or
   a reservation-aware full-budget option. The strategy only sees evidence.
5. **Allocate.** Fundable candidates are ranked by observed efficiency, then
   filled up to the tighter of the ad cap, scope cap, and remaining budget.
6. **Explain.** Creative recommendations, completed comparisons, proposed tests,
   evidence references, and the rationale are built from the same evidence.
7. **Audit.** `Plan.trace["audit"]` records evidence grades, intervals, support
   counts, and flags. It is metadata and never changes the CSV values.
8. **Validate the plan.** `validate_plan` enforces the output contract before the
   writer sees it.
9. **Write atomically.** The CSV is written to a temporary file, flushed,
   fsynced, and replaced.
10. **Evaluate independently.** The scored run recomputes every funded placement
    and writes one verdict per case.

## Boundary decisions

### Deterministic core, optional model

The scoring-critical path does not need an LLM. The model gateway is an optional
adapter for image descriptions and validated creative-prose rewrites. It can
rewrite only the `proposed_change` and `reason` text; the ad, element, reference,
source ID, metrics, and allocation remain deterministic. The submitted run
enabled Groq `openai/gpt-oss-20b`, made 110 successful calls, and accepted 30
validated rewrites; provider failures and rejected rewrites fell back to
deterministic prose. A run without a key makes zero hosted calls. Creative prose
can vary; scored numbers and labels do not.

This is a deliberate reliability choice. A marketing budget decision with a
strict numeric contract is a poor place to accept nondeterministic arithmetic.

### Greedy allocation rather than a black-box optimizer

The allocator is a constrained set-selection heuristic: rank fundable placements
by observed efficiency and fill caps. It does not pretend to estimate
cross-channel elasticity or a global optimum from sparse delivery data. The
choice is transparent, fast, and exactly reviewable.

A production portfolio optimizer would need reliable response curves, uncertainty
estimates, and constraints the challenge data does not provide. That upgrade path
is described in [decision_methodology.md](decision_methodology.md).

### Ports instead of framework coupling

The pipeline receives interfaces, not a SQLite store or an HTTP request. This
keeps the core testable and makes the following substitutions possible without
rewriting business rules:

- a different evidence store;
- a different allocation policy;
- a model gateway with a different provider;
- a queue worker or batch runner instead of the CLI.

### Audit separate from decision

The decision audit is intentionally read-only. It can raise concern about thin
evidence without silently changing an allocation. That separation matters: a
risk flag is diagnostic evidence for a human, not a hidden second policy.

## Failure handling

- Invalid request: rejected before planning.
- One bad batch row: isolated; other cases still complete.
- Planner exception: a fallback plan leaves the full budget unallocated rather
  than fabricating spend.
- Provider exception: deterministic fallback.
- CSV write failure: partial file is removed; the previous file is not replaced.
- Missing dataset: readiness fails and the service refuses to start.
- Model key absent: zero-call deterministic run.

## Determinism

Given the same release pack and request, the default path produces the same
plan. The full 500-case run is expected to keep the recorded output hash when
only audit or documentation changes are made.

The release pack is fingerprinted with SHA-256 over relative paths and file
bytes. `/readyz` exposes that fingerprint so an operator can prove which data
version produced a plan.

## What this is not

- It is not a causal incrementality estimator.
- It is not a media-mix model.
- It is not a multi-agent workflow.
- It is not an autonomous spender.

Those choices are explained in the methodology and research notes.
