# Decision methodology

## The decision

For each request, the agent answers three linked questions:

1. Which campaign ads and eligible scopes should receive budget?
2. What primary metric and secondary limit does the evidence support?
3. What creative or test should the client consider next?

The output is a constrained allocation, not a forecast of incremental profit.
Every number must reconcile to the request budget and the records available at
`as_of`.

## Evidence model

### Cutoff

Historical evidence is included only when its report date is on or before the
request's `as_of` date. A result whose settlement date is after the cutoff is
not treated as confirmed. This prevents look-ahead leakage.

### Eligible scopes

A scope is advertisable when `eligible = 1`. A placement is fundable only when
the effective cap is positive and the evidence supports both the primary metric
and the secondary limit.

A zero-cap scope may still appear in decision metrics so the explanation shows
the full evidence base. It cannot receive money.

### Candidate universe

For each eligible scope, the candidate universe is the campaign's own ads that
have at least one delivery on or before the cutoff. Peer ads are benchmarks and
creative inspiration; they are not funded as if they were client ads.

### Effective spend cap

The cap is the tighter of:

- the scope's maximum spend; and
- the latest approved ad-specific limit effective and reported by the cutoff.

Rows that are explicitly not approved or tied to a next cycle are ignored.
Allocation never exceeds the cap, remaining scope capacity, or remaining budget.

## Metric rules

### Primary metric

The request objective determines the primary metric:

| Objective | Observed value |
| --- | --- |
| `cost_per_outcome` | observed spend / confirmed qualifying outcomes |
| `max_confirmed_outcomes` | confirmed qualifying outcomes |
| `net_value` | outcomes × contribution per outcome − spend |

For net-value reservation requests, the plan also carries a projected outcome
and projected net value based on the observed outcome-per-dollar rate. A negative
or unsupported projection is not funded.

### Secondary metric

The secondary metric is computed from its underlying numerator and denominator,
not from an average of percentages. The latest settled snapshot per delivery is
used. The result is compared with the client's operator and limit.

### Status vocabulary

| Status | Meaning |
| --- | --- |
| `confirmed` | Result window has settled by the cutoff. |
| `pending` | A result is expected but not settled. |
| `partial_window` | Some deliveries have settled; others do not. |
| `unavailable` | No usable report, missing count, or zero denominator. |
| `projected` | A forecast, not an observed result. |

Funded placements require confirmed primary and secondary evidence. Pending
evidence is excluded from the allocation, even when it looks promising.

## Allocation rule

The default strategy is:

1. Keep candidates with confirmed primary, confirmed secondary, a positive cap,
   positive observed spend, and at least one qualifying outcome.
2. For `net_value`, keep only positive observed or projected net contribution.
3. Rank by observed efficiency:
   - lowest observed cost per outcome;
   - highest confirmed outcomes;
   - highest observed or projected net value.
4. Fill each candidate up to the tighter of its effective cap, the scope's
   remaining capacity, and the remaining budget.
5. Report leftover money as unallocated.

Ties are broken deterministically by ad ID and scope ID.

### What the allocator does not claim

The allocator does not estimate:

- cross-channel cannibalization;
- saturation or diminishing returns beyond observed spend;
- long-run brand effects;
- incremental lift from observational delivery alone;
- an optimal portfolio under correlated uncertainty.

It is a constrained evidence-first heuristic. That is appropriate for the
challenge contract and safer than presenting an unvalidated optimizer as
causal truth.

## Completed comparisons

A completed test is reconstructed only from recorded arms and their delivery
records at the cutoff. The builder reports:

- the comparison and arm IDs;
- the varied element or elements;
- what stayed fixed;
- each arm's spend, outcomes, primary metric, and secondary rate;
- whether each arm met the secondary limit;
- the best compliant arm when one exists.

If a design changes several things at once, the finding compares the full ads and
does not give one element sole credit. If an arm spans multiple deliveries, the
deliveries are listed and pooled only when the recorded design supports it.

## Proposed tests

A proposed test is emitted when the question asks for one. It names:

- the current and changed arms;
- the element that changes;
- the audience, placement, offer, and other factors held fixed;
- the decision rule on the primary and secondary metrics;
- estimated cost when the request quotes per-arm prices and fees;
- available post-rollout budget and whether the test fits;
- the deadline when the request supplies one.

The proposed cost is not subtracted from `unallocated_budget_usd`. The
unallocated amount is calculated from rollout allocations alone, as required by
the contract.

## Creative recommendations

A creative recommendation is emitted only when the question asks for a concrete
edit, test, or concept. The builder focuses on an ad that matches the requested
surface:

- video opening: cites the strongest observed segment timestamp window;
- image: cites the creative asset and observable product framing;
- copy or delivery message: quotes the relevant copy or CTA.
A model may add an image description or rewrite the recommendation prose when
configured. The model receives the ad, question, objective, success event,
secondary metric, and current recommendation. Its response is accepted only if
it keeps the same ad, element, reference, and source ID, if every number it uses
already appears in the input, if it does not introduce an internal field name or
unbalanced quotation, and if it stays on the requested surface. It cannot invent
a metric or change the allocation. Without a model, copy and segment evidence
drive the recommendation. The submitted run used Groq `openai/gpt-oss-20b`; 30
recommendations passed validation and the rest kept deterministic wording.

## Independent evaluation

`evaluator.py` does not read the agent's conclusions as evidence. It reloads the
source records and checks:

- **Evidence:** campaign ad, case-eligible scope, well-formed references.
- **Reasoning:** reported statuses, values, and comparison structure match an
  independent recomputation.
- **Decision:** caps, budget reconciliation, and the secondary limit are
  respected.

The full scored run has 500/500 contract-valid plans, 500/500 budget
reconciliations, and 500/500 evaluator passes.

## Supervised quality

The only supplied supervised ground truth is the 37 worked sample plans. The
primary supervised metric is micro-F1 over funded `(case_id, ad_id, scope_id)`
placements, because allocation is a set-selection problem, not a single-label
classification.

Recorded sample results:

- funded-placement precision, recall, and F1: 100%;
- exact allocation set: 37/37;
- allocation amount MAE: $0;
- budget reconciliation: 37/37;
- primary/secondary status and value checks: 100%;
- completed-comparison IDs: 100%;
- creative presence, target ad, and normalized surface: 100%;
- creative wording F1: 100%;
- evidence-source precision 100%, recall 85.51%, F1 92.19%.

References follow a claim-scoped, precision-first policy: outcome and secondary
reports support metric claims, binding caps support amounts, and delivery records
are cited only when they explain an unsettled alternative or a requested
delivery investigation. The remaining recall gap is mostly delivery, scope, and
ad provenance that the claim does not require. Exact constants and the
train/test/production scorecard are in
[scoring_and_tradeoffs.md](scoring_and_tradeoffs.md).

Hidden scored labels are not available, so the report never calls full-run
agreement "accuracy". It reports contract, budget, eligibility, cap, and
evaluator compliance instead.

## Uncertainty and decision audit

The plan trace includes an audit for every funded placement:

- a 95% Wilson interval for the secondary rate;
- the margin between the observed rate and the client limit;
- delivery, outcome-report, secondary-report, and limit support counts;
- cap headroom;
- risk flags such as `single_delivery`, `low_outcome_count`,
  `secondary_interval_crosses_limit`, and `allocation_at_cap`;
- an evidence grade (A, B, or C) based on experiment availability and risk flags.

The interval is descriptive. It is not a causal confidence interval and does not
change the approved allocation. Its purpose is to stop a reviewer from treating a
small-sample secondary rate as precise.

## Causal validity

Observational delivery data can show association: the placement with the lowest
observed cost per outcome may be the best observed performer. It does not prove
that moving the next dollar there creates the same result.

Reasons include:

- targeting and auction selection;
- seasonality and market shocks;
- creative-audience match;
- reporting windows that differ by channel;
- spend saturation;
- reverse causality from budget decisions.

Completed randomized or well-designed comparisons are stronger evidence. The
agent uses them when present and avoids attributing an effect to an element when
the design does not isolate it.

A real-world incrementality program would add:

1. randomized geo holdouts or switchback tests;
2. pre-registered decision rules and power calculations;
3. hierarchical Bayesian response curves with credible intervals;
4. calibration between experiments and always-on measurement;
5. portfolio optimization with uncertainty and business constraints;
6. privacy-safe data clean rooms for cross-party measurement.

Those are roadmap items, not claims about this submission.

## Reproducibility

Submitted model-backed path (Groq key supplied at runtime):

```powershell
python code/main.py --quality
```

Offline deterministic fallback:

```powershell
python code/main.py --no-llm --quality
```

Both regenerate:

- `output.csv`;
- `code/evaluation/evaluation.md`;
- `code/evaluation/usage_report.md`;
- `code/evaluation/quality_metrics.md`.

The offline run uses no hosted model, no network calls, and no random seed. The
submitted run made 110 successful Groq calls and used 87,419 total tokens.
Creative prose can vary across provider responses; allocations, amounts, metric
values, comparisons, evidence source IDs, and creative element labels do not.
