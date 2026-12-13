# Decision methodology

For the complete, standalone description of thresholds, formulas, statuses,
agent authority, allocation ordering, comparison intervals, and feature
boundaries, see the [decision reference](decision_reference.md). For exact run
commands and what the results do or do not establish, see
[reproduction and evaluation](reproduction_and_evaluation.md).

## Decision objective

For each request, recommend eligible ads and scopes that advance the primary
business objective while respecting the secondary metric limit. The result is
a recommendation based on evidence available by `as_of`; it is not an
autonomous media-buying action or a forecast of causal incremental value.

## Evidence available to the agent

The evidence builder constructs request-scoped candidates using:

- campaign ads only for client allocations;
- scopes marked eligible for the case;
- deliveries on or before `as_of`;
- the latest qualifying outcome and secondary reports available by the cutoff;
- the effective approved ad limit and scope spend cap;
- completed comparisons, creative metadata, and video segment metrics where
  relevant.

Peer ads are contextual inspiration, never directly fundable campaign
placements. An unsettled or missing measurement remains pending or unavailable;
it is never replaced with a measured zero.

## Agent investigation and recommendation

The agent receives the client's question, financial constraints, objective,
secondary limit, and a compact summary of fundable candidates. It may make up
to three read-only calls to:

1. retrieve the shared campaign brief;
2. inspect an eligible candidate and its report provenance;
3. inspect a completed comparison available by the cutoff; or
4. inspect the ad's copy, CTA, local media metadata, and reported video
   segments.

It then returns a candidate priority order and may defer a candidate with a
reason plus a report/limit source retrieved for that same candidate. Both lists
are validated against the fundable candidate set and inspected source IDs. Unknown
ads/scopes, ungrounded candidate pairs, extra financial commands, malformed
output, or provider errors do not reach the allocator. They trigger an
observable local-evidence fallback.

## Hard allocation constraints

The agent never supplies dollar amounts. The allocation engine calculates
amounts and enforces:

- remaining client budget;
- case eligibility;
- effective ad and scope caps;
- confirmed primary outcome evidence;
- confirmed secondary evidence that satisfies the client's operator and limit;
- positive observed outcome support (and positive net value for
  reservation-style objectives).

Candidate ranks influence ordering, not eligibility. Deferred candidates are
not funded; unsupported residual budget remains unallocated. The output's
`unallocated_budget_usd` is always based on rollout allocations only, not a
proposed future test.

## Metric definitions

| Objective | Evidence-based value |
| --- | --- |
| `cost_per_outcome` | observed spend divided by confirmed qualifying outcomes |
| `max_confirmed_outcomes` | confirmed qualifying-outcome count |
| `net_value` | confirmed outcomes × explicit contribution per outcome − spend |

Where the request is a reservation, the report also records the existing
projection based on observed outcomes per dollar. It remains a projection, not
a causal response curve.

Secondary percentages are recomputed from underlying numerator and denominator
counts, not averaged across delivery-level percentages. Reports with missing
counts, zero denominators, mixed windows, or unsettled data are not treated as
confirmed compliant evidence.

## Comparisons and creative

Completed comparisons are reconstructed from the recorded test arms and
cutoff-safe deliveries. The response distinguishes changed dimensions from
held-fixed dimensions and reports the full ads when multiple attributes vary.
It does not assign a creative element sole credit unless the design isolates
that element.

Proposed comparisons identify the changed element, held-fixed audience and
placement factors, decision rule, estimated test cost when supplied, available
post-rollout funds, and timing when the request includes a usable deadline.
Test spend is not subtracted from the output's rollout unallocated amount.

Creative recommendations are request-driven and cite available copy, image,
video, or segment evidence. Local media inspection only reports measurable
metadata when decoders are available. It does not infer OCR, objects, people,
or audio that the data does not contain. Optional hosted image descriptions are
model observations, not performance evidence.

## Causal limits

Historical efficiency is association, not proof that the next dollar will
produce the same result. The supplied archive has sparse comparisons and does
not identify general causal spend response, saturation, cross-channel
cannibalization, or incremental lift. The agent should use randomized
comparisons where available, state limitations, and recommend a future test
when the evidence could change the decision.

The agent's dynamic investigation can improve relevance and context selection;
it cannot manufacture causal identification. A real production deployment
should add controlled geo/holdout experiments and validated response models
before claiming incremental profit.

## Independent checks

Before emission, the plan is checked for budget reconciliation, evidence
references, cap and scope compliance, candidate fundability, metric integrity,
comparison provenance, and creative sources. The scored-run evaluator reloads
source records and independently recomputes the decision metrics. Worked
sample quality is regression evidence, not proof of performance on hidden or
future business data.
