# Evaluation and engineering trade-offs

## One consistent decision policy

The funded-placement policy is precision-first: do not fund a candidate unless
its campaign/scope is eligible, primary outcome evidence is confirmed and
positive, secondary evidence is confirmed and within the client's limit, and
approved cap headroom exists. If the evidence is missing or unsettled, retain
the budget as unallocated. The accepted trade-off is opportunity cost from
false negatives; monitor eligible alternatives, deferrals, and unallocated
budget rather than weakening a financial or evidence guard.

This is a business safety policy, not a learned classification threshold. The
offline classifier's diagnostic 0.5 threshold is not used by the runtime
allocator. The sample report's precision, recall, and micro-F1 are comparisons
with public worked examples, not runtime objectives or held-out accuracy.

## Separate examples from evaluation

- The 37 public worked plans are regression-compatibility examples that were
  available during development. They are not a holdout.
- The 500 scored requests have no public gold plans. Their evaluator checks
  contract compliance, evidence, budget arithmetic, eligibility, caps, and
  metric limits; a pass is not accuracy or business lift.
- Production quality requires prospective evaluation against reviewed
  outcomes and controlled experiments.

See [reproduction and evaluation](reproduction_and_evaluation.md) for the
current exact counts and their claim boundaries.

## Agent, model, and numeric trade-offs

When enabled, the agent can inspect request-scoped evidence and order or defer
fundable candidates. Every preference and deferral needs 1-5 source IDs
retrieved for that exact candidate. The model cannot set spend. The independent
allocator applies exact amounts, caps, and budget arithmetic. If a valid model
priority overrides observed efficiency, the result is marked
`priority_constrained`; do not call it globally optimal.

The local fallback is reproducible and transparent, but it is a
historical-efficiency policy, not the preferred adaptive agent. Traces and
`/v1/meta` identify which mode ran. The optional predictive models and observed
response curves are diagnostic and non-causal; they are not used for
allocation.

Agentic text and priorities can vary with provider/model versions. Pin
versions, review data-sharing terms, retain decision traces and usage reports,
and regenerate the full evaluator after prompt, model, or rule changes.

## Release acceptance checks

1. Run tests against all 37 public worked examples; describe these as
   compatibility regressions, not holdout validation.
2. Test the model boundary with mocks for tool use, provenance mismatch,
   malformed output, call limits, and provider failure.
3. Generate one plan per scored request and run the independent evaluator on
   every case.
4. Verify schema, budget reconciliation, eligibility, spend caps, secondary
   limits, and that every funded action has cited evidence.
5. In a hosted-model pilot, review agent/fallback modes, candidate-level
   citations, unallocated budget, provider usage, costs, and human decisions.
6. Confirm secrets and unapproved data remain outside the package and
   deployment boundary.

Do not combine reports from different runs. See the [decision reference](decision_reference.md)
for exact formulas and [production governance](production_governance.md) for
deployment limits.
