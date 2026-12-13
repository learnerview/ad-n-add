# Architecture review

**Review date:** 2026-12-13
**Scope:** request-to-plan flow, evidence tools, allocation constraints, API,
tests, and release documentation.

## Finding

The runtime now supports an adaptive, bounded decision agent when a provider
is configured. The agent can investigate request-specific evidence through
four read-only tools and influence candidate priorities or deferrals. The
planner validates its candidate choices, computes all dollar amounts locally,
and blocks plans that fail financial, evidence, or output invariants.

This is materially different from a rule-only planner, but it is not an
autonomous buyer or a causal optimizer. Without a configured provider, the
service runs an explicitly reported local evidence fallback.

## Runtime path

1. `PlanningService` validates request fields.
2. `IntentParser` extracts structured request hints.
3. `EvidenceBuilder` creates a request-scoped, cutoff-safe candidate inventory.
4. `AgenticDecisionAgent` makes at most three read-only evidence calls and
   returns candidate priorities/deferrals.
5. `ConstrainedAllocationOptimizer` enforces objective eligibility, budget,
   scope capacity, and candidate caps.
6. Creative, comparison, reference, and rationale builders produce the plan.
7. Grounding checks, `DecisionCritic`, and application validation gate output.
8. The evaluator independently reloads source data for the scored run.

## Safety and correctness controls

- The agent cannot set allocation amounts or execute external actions.
- Tool calls are allowlisted, typed, scoped to the current request, and
  iteration-limited.
- Every accepted priority and deferral cites 1-5 report/limit IDs retrieved
  for that exact ad/scope; mismatched provenance rejects the model response.
- Invalid provider output or a provider failure is visible in the execution
  trace and falls back to the local evidence policy.
- Confirmed primary and compliant secondary evidence are required before
  funding.
- Report dates and delivery dates are checked against `as_of`.
- Independent evaluation checks allocations and reported metrics against
  source records.
- `trace.allocation_solution` records allocation amounts, residual budget,
  objective value, and whether ordering was exact-continuous, priority-
  constrained, or reservation-based.

## Remaining risks

- Model priorities can be inconsistent or biased even when structurally valid;
  final evaluator checks do not prove business lift.
- The offline fallback remains a historical-efficiency policy and is less
  adaptive than the agentic path.
- Hosted inference and the response cache require data-sharing and retention
  approval.
- Historical data does not identify marginal spend response. A/B tests are
  sparse, and conclusions must be limited to their design and measurement.
- Latency, cost, provider availability, and model-version stability require
  monitoring in the deployment environment.
- Source-ID checks and arithmetic validation do not prove semantic truth in
  model-generated creative language.

## Release checks

Run the test suite, sample regression report, full scored evaluator, and usage
report for every release. Compare provider-backed agent traces separately from
the local fallback; never describe fallback results as model-generated.
