# System rationale and interview guide

This guide is a concise explanation of the actual implementation and its
verified limits. Use the [decision reference](decision_reference.md) for the
complete formulas and the [reproduction guide](reproduction_and_evaluation.md)
for exact run evidence.

## Product decision

The planner optimizes the client's stated qualifying outcome subject to its
secondary metric, eligible placement, spend caps, and remaining budget. It
does not maximize clicks as a proxy, forecast causal lift from observational
history, or execute an ad purchase. Unsupported spend remains unallocated.

## Why use a bounded agent

Keyword rules alone cannot interpret every phrasing or determine which
request-specific evidence matters. When enabled, a language-model agent can
inspect a brief, a candidate, a completed comparison, or creative details, and
then suggest an order or defer a candidate. It has at most three read-only
tool calls plus one final response. Every priority and deferral requires 1-5
source IDs retrieved for that same ad/scope.

The model cannot add a candidate, set a dollar amount, change a computed metric,
override a cap or limit, or execute a campaign. The deterministic local
allocator applies amounts. If the agent fails validation or provider calls
fail, the trace explicitly records local fallback. This makes the language
model a bounded decision participant rather than the whole system.

## Exact rules worth knowing

| Rule | Current implementation |
| --- | --- |
| Fundable candidate | Eligible client ad/scope; positive historical spend; confirmed primary metric with positive outcomes; confirmed secondary metric meeting the requested operator/limit; positive or unbounded effective cap. |
| Priority/defer provenance | 1-5 outcome, secondary, or limit source IDs retrieved from `inspect_candidate` for the same pair; all cited pairs must have been inspected. |
| Allocation order | Agent priority first, then descending observed efficiency, then ad ID and scope ID. With model priorities, trace status is `priority_constrained`. |
| Budget rounding | Allocation amounts rounded to cents; allocation plus residual reconciles within `$0.011`. |
| Agent response | At most 3 tools, 12,000 response characters, 600 summary characters, 20-180 defer-reason characters, 100 characters per tool argument. |
| A/B primary interval | 400 delivery-bootstrap resamples, fixed seed `73`, percentile 95% interval, omitted with fewer than 20 finite draws. Effect is arm B minus arm A. |
| A/B secondary interval | Normal approximation with `z = NormalDist().inv_cdf(0.975)` for percentage-point risk difference; omitted unless both arms have positive numerators and denominators. |
| Quality tolerances | Budget and matching allocation amounts: `$0.011`; worked-example metric values: `0.02`. These are comparison tolerances, not business thresholds. |
| Offline features | 44 columns (14 categorical, 30 numeric); 19 describe post-delivery activity. The offline models are not used in runtime allocation. |

`decision_reference.md` documents statuses, metrics, limits, reservation
formula, test costs, creative behavior, all feature names, and the offline
training setup.

## Consistent precision/recall position

The funding policy intentionally favors precision over recall because an
unsupported placement or known secondary-limit breach can cause direct
financial and client harm. The accepted failure mode is missing a potentially
good opportunity and leaving budget unused. Monitor unallocated budget,
fundable alternatives, and agent deferrals. Do not weaken the hard evidence
gate merely to raise recall.

The sample precision/recall and micro-F1 scores compare against public worked
examples; they are not holdout performance or live-agent accuracy. The
500-case evaluator checks implemented compliance rules, not a gold business
decision.

## Model and feature boundary

The runtime does not use a trained tabular model or numeric classifier
threshold to allocate. Optional offline models estimate historical observed
outcomes; they include spend and engagement features measured after delivery.
They are not pre-decision or causal response models. Training selects a
diagnostic regressor by lowest campaign-holdout MAE (25% campaign holdout,
seed `7`); case holdout uses seed `11`, and temporal validation splits at
`2026-06-01`. The secondary classifier's diagnostic threshold is `0.5`, but
the classifier remains disabled for financial decisions.

## Evaluation facts to state precisely

For the documented release, run `python code/main.py --no-llm --quality`:

- 500/500 scored rows were produced and passed the independent implemented
  checks.
- All 37 public worked-example plans matched their allocation sets and amounts
  in the regression report.
- The final usage report records zero hosted model calls and zero tokens.
- Agentic behavior is covered by mocked tests plus a six-case live Groq smoke
  validation of the native tool loop; the provider's free-tier 8k TPM cap
  prevented a full 500-case live run, so hosted-model quality and business lift
  remain unestablished.

Do not call the first two numbers "accuracy" or evidence of generalization.
For the latest test count and all current totals, use the generated
`evaluation/implementation_report.md`, `quality_metrics.md`, and
`usage_report.md`; never quote figures from an earlier run.

## Short interview answers

**Why not deterministic end to end?**

The agent can choose which evidence to inspect and express a contextual
preference. Code is deterministic where correctness is contractual: cutoff,
metrics, eligibility, caps, budget arithmetic, provenance checks, and output
validation.

**How do you prevent hallucinations?**

There is no absolute hallucination guarantee. Funded choices are bound to
retrieved campaign evidence, the model's priority/defer source IDs must match
the exact inspected candidate, local arithmetic is not generated by the model,
and grounding plus critic/evaluator checks block known contradictions.
Natural-language creative claims still need human review.

**What is the precision/recall trade-off?**

The allocation gate is precision-first: reject unsupported funding, accept
that a good alternative may be missed, and monitor missed eligible options and
unallocated dollars. Do not change that policy case by case.

**What was actually evaluated?**

The 37 public worked examples are compatibility regressions, and the 500
scored requests are checked for implemented constraints without gold labels.
Neither establishes hidden-case accuracy, provider quality, or business lift.

**Is this ready for autonomous production?**

No. It is an auditable challenge submission and recommendation service, not a
production-certified or autonomous buying system. Synthetic data and the lack
of prospective/causal validation remain. Live hosted inference was smoke-tested
on a six-case sample but not at full 500-case scale, and data-retention and
ingress policies must be approved before real client use. Authentication fails
closed by default and the container builds locally, but target-CI deployment
checks still apply. Keep human approval mandatory.

## Design review questions

1. Can each allocation be traced to the correct cutoff-safe reports and a
   matching rationale?
2. Did every accepted model preference cite source IDs from the matching
   candidate inspection?
3. Were secondary report windows compatible and the client's exact limit met?
4. Did the model priority alter the efficiency order, and does the trace say
   `priority_constrained`?
5. Are provider retention, latency, usage costs, and fallback rates approved?
6. Are any causal or generalization claims supported by a prospective design?

See [architecture](architecture.md), [decision methodology](decision_methodology.md),
and [production governance](production_governance.md) for implementation and
deployment detail.
