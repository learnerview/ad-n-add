# Decision and Algorithm Reference

This is the standalone explanation of the planner's inputs, rules, formulas,
limits, and outputs. It is written for reviewers and operators who should not
need to reconstruct the algorithm from the source.

## What the service does

For one marketing request, the service recommends eligible campaign ad/scope
placements, calculates allocation amounts, reports the evidence and limits,
and optionally designs a future test. It does not launch ads, spend money, or
estimate causal incremental lift. A human must approve any real-world action.

The operational planner is hybrid, not "LLM decides everything":

1. Local code parses request hints and reconstructs cutoff-safe evidence.
2. If enabled, a bounded model agent can inspect evidence and rank or defer
   fundable placements.
3. Local code calculates all dollar amounts and blocks invalid plans.
4. A separate evaluator reloads the source records and checks the output.

The model's priorities can change which compliant placement receives budget.
The model cannot make an ineligible or unmeasured placement fundable, set an
amount, change a metric, or execute a campaign.

## Request-to-output path

| Step | Input | Decision/output |
| --- | --- | --- |
| Request selection | `case_id`, `campaign_id`, `as_of`, objective, success event, secondary limit, budget | Select the request and its shared campaign brief. |
| Scope/ad join | Case scopes and campaign ad catalog | Consider only client campaign ads and scopes with `eligible == 1`; peer ads are never fundable. |
| Delivery join | `scope_id`, `ad_id`, delivery records | Include only deliveries dated on or before `as_of`; sum their spend. |
| Metric reconstruction | Per-delivery outcome and secondary reports | Select cutoff-visible snapshots, apply settlement rules, calculate metrics from counts. |
| Candidate gate | Metrics plus effective caps | Mark a candidate fundable only when every required fact is confirmed and compliant. |
| Agent investigation | Fundable candidate inventory and four read-only tools | Optionally inspect evidence, then provide cited preferences and/or cited deferrals. |
| Allocation | Fundable inventory, objective, budget, caps, agent preferences | Calculate cents, enforce shared caps, and leave unsupported residual budget unallocated. |
| Narratives and audit | Allocations, comparisons, creative data, source records | Build recommendations, citations, rationale, critic result, and trace. |
| Output/evaluation | Complete plan | Validate output shape and independently recompute the scored cases. |

The implementation map is [ports and adapters](../orchestrate/ports.py),
[intent parsing](../orchestrate/intent.py),
[evidence construction](../orchestrate/evidence.py),
[metric calculation](../orchestrate/metrics.py),
[agent loop](../orchestrate/agentic.py),
[allocation](../orchestrate/allocator.py),
[comparison analysis](../orchestrate/experiment.py),
[evidence references](../orchestrate/refs.py),
[grounding](../orchestrate/grounding.py), and the
[independent evaluator](../orchestrate/evaluator.py).

## Cutoff and evidence rules

`as_of` is an inclusive historical cutoff:

- Ignore deliveries after `as_of`.
- Ignore outcome, secondary, comparison, and video-segment reports published
  after `as_of`.
- A report whose `settles_on` date is after `as_of` is not confirmed, even if a
  count is present.
- Missing, unsettled, partial, or zero-denominator evidence is not substituted
  with a measured zero.
- A comparison arm is included only when its report and delivery are both
  available by the cutoff.

For each delivery, the outcome engine matches the request's `success_event`,
then prefers a row with `stage == "outcome"` and the latest visible report
date. It aggregates one selected row per delivery. Secondary metrics likewise
use one latest visible row per delivery, but are combined from their counts,
not by averaging delivery-level percentages.

### Metric status

| Status | Meaning in this planner |
| --- | --- |
| `confirmed` | The required count(s) are present and no supplied `settles_on` date is after `as_of`. A missing `settles_on` date is not itself treated as pending. |
| `pending` | Evidence is missing a required count or has a supplied settle date after `as_of`, with no confirmed aggregate to report. |
| `partial_window` | Some observations are confirmed but another required observation remains unsettled. The aggregate value is withheld. |
| `unavailable` | No matching report, zero denominator, incompatible secondary windows, or a required value cannot be calculated. |
| `projected` | A forecast rather than an observed value. The scored allocator does not use a generic model forecast. |

Secondary reports with conflicting known, non-zero `window_days` are not
pooled. A zero denominator is unavailable, not a 0% rate.

### Spend limits

For an ad/scope pair, eligible ad-limit rows must have both `effective_on`
and `reported_on` on or before `as_of`. Rows whose reason contains
`"not approved"` or `"next-cycle"` are excluded. The latest remaining row,
ordered by effective date and then report date, is used. A non-positive
approved ad cap produces zero headroom. Otherwise the effective cap is the
minimum of the available approved ad cap and scope cap; if neither exists, the
cap is unbounded. The allocator separately tracks aggregate remaining scope
headroom while filling placements.

## Metric formulas and candidate gate

Let `S` be the sum of eligible delivery spend, `O` the confirmed qualifying
outcome count, `N` the sum of secondary numerators, and `D` the sum of
secondary denominators.

| Request objective | Reported primary value | Fallback allocation efficiency |
| --- | --- | --- |
| `cost_per_outcome` | `S / O`, only when `O > 0` and outcomes are confirmed | `O / S`, when both are positive; sorting high-to-low minimizes observed cost per outcome. |
| `max_confirmed_outcomes` | `O`, when outcomes are confirmed | `O / S`, when both are positive; this is historical outcomes per dollar. |
| `net_value` | `O * contribution_per_outcome - S`, when the contribution is known | `(O * contribution_per_outcome - S) / S`; only positive-efficiency candidates are eligible for this objective. |

The secondary percentage is `100 * N / D` when the report set is confirmed,
all windows match, and `D > 0`. Its limit check is exactly the request's
operator: `value <= limit` or `value >= limit`.

A candidate is fundable only if all of these are true:

1. It is a client campaign ad in a case scope with `eligible == 1`.
2. It has cutoff-safe delivery with positive historical spend.
3. The qualifying outcome is confirmed, has a value, and `O > 0`.
4. The secondary metric is confirmed and its limit check is `true`.
5. Its effective cap is either unbounded or greater than zero.

This is the evidence-fundable gate used to build the agent's candidate
inventory. The optimizer applies one additional economic filter: ordinary
`net_value` candidates require positive net value per observed dollar; a
reservation candidate requires positive projected net value. For the other
two objectives, the positive outcomes and spend above imply positive observed
efficiency. Any failed evidence or objective-specific condition blocks
allocation. This is a precision-first safety policy: the planner prefers an
explicit unallocated amount over unsupported spend or a known secondary-limit
breach. Opportunity cost is visible in rejected candidates and unallocated
budget; it does not override the gate.

### Contribution and reservation handling

For `net_value`, contribution is selected in this order: an explicit
ad-specific contribution parsed from the question, request-level
`outcome_value_usd`, then an approved ad-limit reason containing an explicit
per-qualifying-outcome contribution. If none is available, net value is
unavailable. The explicit parser associates each dollar amount with the next
`ad_<digits>` ID found within the following 60 characters; the first parsed
amount for an ad is retained. It is a constrained text parser, not semantic
understanding.

If `incentive_cost_usd` is present for a `net_value` request, intent is
reservation-style. The planner estimates:

```text
feasible_budget = min(request_budget, effective_cap)  # when a cap exists
projected_outcomes = floor(feasible_budget * observed_outcomes / observed_spend)
projected_net = projected_outcomes
                * (contribution_per_outcome - incentive_cost_per_outcome)
                - feasible_budget
```

Only a positive projected net-value option may be selected. The reservation
allocator funds at most one ad/scope pair, up to its cap; it does not split a
reservation across alternatives. This arithmetic scales historical rates and
is a projection, not a causal estimate.

### Worked arithmetic example (illustrative, not a scored case)

Suppose the budget is `$100`, both placements pass the primary and secondary
evidence gates, and both scope caps have enough room:

| Placement | Historical spend | Confirmed outcomes | Primary cost | Efficiency | Effective cap | Secondary |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| A | `$200` | `25` | `$8` per outcome | `0.125` outcomes/USD | `$40` | `2/50 = 4%`, limit `<= 5%` |
| B | `$150` | `15` | `$10` per outcome | `0.100` outcomes/USD | `$100` | `0/10 = 0%`, limit `<= 5%` |

With no agent preference, A is first: allocate `$40` to A, then `$60` to B,
leaving `$0` unallocated. If the agent ranks B first after inspecting and
citing B's evidence, B receives `$100` and A receives `$0`. Both plans obey
the hard limits, but the second is **priority-constrained**, not globally
optimal for historical outcomes per dollar. Neither plan establishes that the
next dollar will reproduce past performance.

## Agent authority and exact response limits

When enabled, the model can call only these request-scoped, read-only tools:

- `get_campaign_brief`
- `inspect_candidate`
- `inspect_comparison`
- `inspect_creative`

The model loop allows at most **3 tool calls**, followed by a final response
(at most 4 model completions). It has no SQL, shell, browser, write, or media
buying tool. The provider gateway is separate from the tool loop and may
receive the prompt or selected creative data when enabled; approve data sharing
before enabling it.

| Guard | Exact current value |
| --- | ---: |
| Tool calls per decision | 3 |
| Tool argument string length | 100 characters |
| Model response size | 12,000 characters |
| Decision summary size | 360 characters |
| Deferral reason length | 20-180 characters |
| Evidence IDs per priority or deferral | 1-5 |
| Candidate copy / CTA / media path in creative tool response | 500 / 120 / 300 characters |
| Video segments returned per creative inspection | 20 |
| Provider temperature default | 0 |
| Provider retries default | 2 retries after the first attempt |
| Provider timeout default | 60 seconds per attempt |

Every model-ranked candidate must have been inspected with
`inspect_candidate`. Each priority must cite 1-5 outcome, secondary, or limit
IDs returned for that exact ad/scope pair in the same request. A priority
without a matching retrieved citation, a cross-candidate citation, an unknown
candidate, malformed JSON, invalid tool arguments, or provider failure is
rejected and produces an explicit `local_evidence_fallback`. Deferrals have
the same same-candidate citation requirement plus a reason. A candidate cannot
be both prioritized and deferred.

The `priority_evidence` trace field maps each accepted preference to its
retrieved IDs. A final ranking is only a preference order; unlisted fundable
candidates remain available after ranked candidates. With no valid model
preferences, the local fallback orders by historical efficiency and stable
ad/scope IDs.

## Allocation order and optimality

For ordinary objectives, the optimizer orders candidates by:

1. Explicit agent priority (when present).
2. Descending historical efficiency.
3. Ad ID, then scope ID, for deterministic ties.

It assigns the minimum of remaining client budget, candidate effective cap,
and remaining aggregate scope cap. Every amount and residual is rounded to
cents. The budget equation must hold within `$0.011`:

```text
sum(allocation_usd) + unallocated_budget_usd = request_budget_usd
```

With no agent priorities, descending marginal efficiency solves the
continuous linear allocation objective for the supplied per-candidate and
shared-scope caps. With model priorities, those preferences deliberately
override efficiency order. The JSONL/API trace's `allocation_solution`
contains the actual allocations, residual, objective value, and status:

- Ordinary objectives report `exact_continuous` without a valid model
  preference or `priority_constrained` when one is applied.
- Reservation-style `net_value` reports `single_reservation_heuristic` without
  an applied preference or `priority_constrained_reservation` when a preferred
  option is selected.

For ordinary objectives, `objective_value` is the sum of allocation dollars
times observed efficiency. For reservations, it is the selected candidate's
projected net value; it is zero when no option is selected.

Do not describe a priority-constrained plan as the global historical-efficiency
optimum, or a reservation projection as causal lift. The challenge CSV does not
include execution traces; they are stored separately in `agent_traces.jsonl`.

Agent deferrals are removed before allocation. Caps, budget, confirmed outcome
evidence, and the secondary limit remain non-overridable. The planner does not
invent minimum spend increments or spend unsupported residual budget.

## Intent, creative, and comparison behavior

`IntentParser` currently uses explicit regular expressions, not an LLM, to
decide whether to emit a creative recommendation or proposed test, parse
test-arm prices/fees, identify dates, and extract ad-specific contribution
amounts. A bare mention of "video" is not necessarily a request for a
creative edit. A request to propose or change a concrete surface is required.
Reservation mode is selected from `net_value` plus an incentive cost, not from
the word "reservation".

Creative behavior:

- Copy and CTA are read from the ad catalog; video segment reports are filtered
  by `as_of`.
- For a video request with segment data, segments are ranked by CTA click
  count, then by clicks divided by playbacks at the start of the segment.
- Local image/video inspection reports measurable metadata only. It does not
  infer OCR, objects, people, or audio.
- When enabled, image descriptions and creative prose may use a hosted model.
  Prose checks constrain shape, numbers, quoting, and the requested surface;
  they do not prove semantic truth. Treat generated prose as a recommendation
  for human review, not a verified observation.

Completed comparisons use recorded arms and cutoff-safe delivery records.
Compared dimensions include ad/copy/CTA/media, market, audience, platform,
device/OS, language, age band, placement, and delivery dates. If multiple
dimensions change, the result belongs to the full variants, not one isolated
element.

The comparison report uses:

- Primary effect: arm B minus arm A.
- Primary uncertainty: 400 delivery-level bootstrap resamples with fixed seed
  `73`; the displayed percentile interval is 95% (`2.5th` to `97.5th`) and is
  omitted if fewer than 20 finite draws remain.
- Secondary uncertainty: a normal-approximation risk-difference interval
  using `z = NormalDist().inv_cdf(0.975)`, expressed in percentage points.
  It is omitted unless both arms have positive numerators and denominators.
- `practical_significance = interval_excludes_zero` means only that the
  approximate primary interval excludes zero; it is not a p-value, a power
  calculation, or proof of causality.
- Assignment status is inferred from phrases in the stored assignment notes.
  The `compromised` check runs first and matches phrases including "unlinked
  roster", "cannot be joined", "overlap", "repeat shoppers", "legacy CRM", and
  "migrated draft". Otherwise, `randomized` matches phrases including "random",
  "mutually exclusive arms", "disjoint subjects", "passed deduplication", and
  "established before randomization". This text heuristic does not inspect an
  assignment log; `randomized` is not independently proven, and missing or
  ambiguous notes remain `unknown`.

Proposed-test media cost is `2 * per_arm_cost + one_time_fee`. `fits_budget`
compares that estimate with rollout `unallocated_budget_usd` plus a
`$0.000000001` tolerance; test cost is not subtracted from the rollout
allocation. For a requested test-start date, it is considered feasible only if
it falls between `as_of` and the request's decision deadline. For a requested
result date, the plan reports the unique historical secondary reporting
window and available calendar days. The dataset does not provide a planned
sample size, pacing, or future test delivery duration, so
`delivery_duration_days` and `required_delivery_days` remain `null`. If the
reporting window alone exceeds the available days, the plan marks the deadline
infeasible; otherwise overall feasibility remains `unknown` rather than
claiming that reporting time alone covers delivery and reporting. These are
planning estimates, not delivery or reporting guarantees.

## Evidence chain and emission gates

For each allocated placement, the output includes the request ID, the
qualifying outcome report, and secondary report IDs; a binding cap must have a
scope or approved ad-limit reference. Creative sources and completed
comparison IDs are also cited. The rationale is generated from the same
computed candidates and must name each funded ad and region.

Three checks have distinct responsibilities:

1. `assert_grounded` blocks missing or duplicate references, unsupported
   allocations, missing outcome/secondary/cap references, uncited creative or
   comparison claims, and a rationale that omits an allocated ad or region.
2. `DecisionCritic` blocks budget mismatch, non-fundable candidates, unmet
   secondary limits, scope-cap excess, missing decision metrics, and uncited
   creative/comparison records.
3. Request/plan validation checks finite amounts, required arrays, valid
   statuses, non-empty references, required comparison decision rules, and
   budget reconciliation. The evaluator then reloads raw source records and
   independently checks the scored plans.

These are deterministic consistency and provenance checks, not a semantic
entailment model. They make evidence alignment a hard pipeline requirement but
cannot guarantee that every natural-language creative sentence is true.

## Trace-only evidence grades and risk flags

The trace's decision audit is descriptive and never changes allocations.
Funded-placement grades are:

- **C** if primary or secondary status is not confirmed, delivery count is
  `<= 1`, qualifying outcomes are `< 5`, observed spend is `< $50`, or the
  secondary 95% Wilson interval crosses the client's limit.
- **A** if none of those C conditions applies and at least one completed
  comparison is available.
- **B** otherwise.

The secondary interval is a 95% Wilson score interval using `z = 1.96` and
the pooled numerator/denominator counts. Other audit flags include a secondary
margin `<= 2` percentage points (`secondary_near_limit`), allocation within
`$0.011` of a cap, no completed comparison, unallocated budget above
`$0.011`, and pending/partial candidate evidence. These are review signals;
they are not causal confidence intervals and are not extra eligibility
thresholds.

## Precision/recall policy

The product policy is consistent and explicit: **fail closed on unsupported
funding**. A candidate with unconfirmed primary data, unsettled secondary
data, a breached limit, or no approved spend headroom is not funded. This
favors precision in the high-impact allocation action; the accepted cost is
possible missed opportunity and unallocated budget. Monitor missed fundable
inventory, deferrals, and unallocated budget rather than overriding the gate
to raise recall.

The micro-F1 and precision/recall tables in the quality report are
compatibility comparisons against public worked examples only. They are not
the runtime policy, do not set a classifier threshold, and are not estimates
of performance on the 500 scored requests or future campaigns.

## Predictive-model study boundary and exact feature inventory

The optional `orchestrate.ml` package is offline diagnostic research. Its
models are not loaded by the online pipeline and do not determine runtime
priorities or spend. The current runtime uses no trained tabular model and no
learned numeric classification threshold.

The offline training frame has **44 columns: 14 categorical and 30 numeric**.
The exact feature groups are:

**Categorical (14):** `objective`, `platform`, `channel`, `country`, `region`,
`audience`, `device`, `os`, `language`, `age_band`, `cta`, `media_kind`,
`campaign_id`, `brand`.

**Numeric (30):** `impressions`, `clicks`, `interactions`, `video_starts`,
`spend_usd`, `ctr`, `cpc`, `cpm`, `interaction_rate`, `video_start_rate`,
`scope_cap_usd`, `ad_cap_usd`, `effective_cap_usd`, `budget_usd`,
`outcome_value_usd`, `incentive_cost_usd`, `secondary_limit_pct`,
`days_delivery_to_asof`, `delivery_month`, `delivery_dow`, `as_of_ordinal`,
`ad_copy_len`, `media_count`, `is_eligible`, `has_ab`,
`has_video_segments`, `video_segment_count`, `video_segment_cta_clicks`,
`video_segment_playbacks`, `video_segment_completions`.

Nineteen columns describe post-delivery activity (spend, engagement, timing,
and delivered-test/media fields); the remaining 25 are designated
pre-decision features in `features.py`. The historical outcome models use the
44-column frame for retrospective prediction, so they are not valid
pre-decision allocation models.

The offline training script labels only eligible deliveries with confirmed
outcomes and positive spend. It compares pooled/partial-pooling baselines,
Ridge (`alpha=1`), a 300-tree random forest (`min_samples_leaf=3`,
`max_features=0.5`, seed `0`), and two histogram gradient-boosting regressors
(Poisson and squared-error; 300 iterations, learning rate `0.05`, at most 15
leaf nodes, minimum leaf size 20, `l2=1`, seed `0`). It chooses the lowest-MAE
model on a campaign holdout (25%, seed `7`); case holdout uses seed `11`, and
temporal validation splits at `2026-06-01`. The secondary classifier uses a
0.5 classification threshold for diagnostics and remains disabled for spend
decisions unless it beats baseline gates. These splits do not identify causal
lift.

See [predictive-model boundary](../evaluation/ml_validation.md) for diagnostic
results and limits, and [reproduction and evaluation](reproduction_and_evaluation.md)
for exact commands and interpretation of the current run.

## Design and operational interpretation

The code uses small ports and a composition root to separate data access,
metrics, allocation, model access, and delivery interfaces. This supports
several SOLID principles, especially single responsibility and dependency
inversion; it is not a formal certification of every SOLID principle.

No hosted model request is made by the documented release command. A provider
enabled in a real deployment can introduce variable preferences and prose.
Record model/provider version, dataset fingerprint, tool evidence, run mode,
tokens, failures, and output evaluator results for each controlled test.
