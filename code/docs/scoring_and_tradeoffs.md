# Scoring, models, thresholds, and trade-offs

This document records the exact decision rules, thresholds, model boundaries,
evaluation tiers, and trade-offs used by the submission.

## Short answer

- **No API key is required for a valid run.** The allocation, metric, cap,
  comparison, and evaluation logic is local and deterministic.
- **The submitted CSV used optional Groq enrichment** (`openai/gpt-oss-20b`)
  for creative prose. The run made 110 successful text calls (65,206 input and
  22,213 output tokens); 30 creative recommendations passed validation and the
  rest kept deterministic wording. No key is included in the submission.
- **No ML model is trained.** The submission is a rule-based decision system
  evaluated against the 37 worked sample plans. There is no train/validation
  loss to report.
- The model is enrichment only. It cannot change eligibility, caps, metrics, or
  allocation. Removing the key changes prose, not the scored numbers.
- Supervised quality is measured on the 37 sample plans. Production quality on
  the 500 scored requests is measured as contract, budget, cap, and evaluator
  compliance because hidden gold labels are not available.

## Decision algorithm

For each request:

1. **Validate** the case ID, campaign ID, `as_of`, deadline, budget, secondary
   metric, operator, and limit.
2. **Parse intent** from the question:
   - whether a creative recommendation is requested;
   - whether a proposed test is requested;
   - whether the request is a reservation-style net-value decision;
   - explicit per-ad contribution values, per-arm price, one-time fee, and test
     deadline when quoted.
3. **Build the evidence bundle** from records available at `as_of`:
   - eligible scopes (`eligible = 1`);
   - campaign ads with at least one delivery by the cutoff;
   - spend, qualifying outcomes, and secondary numerator/denominator;
   - the tighter of the scope cap and the latest approved ad limit.
4. **Filter fundable candidates**:
   - primary metric confirmed and present;
   - secondary metric confirmed and compliant with the client operator/limit;
   - positive cap or no cap;
   - positive spend;
   - positive qualifying outcomes.
5. **Allocate**:
   - default: sort by efficiency descending, then ad ID, then scope ID; fill each
     candidate up to `min(candidate cap, remaining scope cap, remaining budget)`;
   - reservation: consider only fundable candidates with positive projected net
     value; choose at most one full-budget reservation, sorted by projected net
     value descending then observed spend ascending;
   - never exceed a cap or the client budget; leave the rest unallocated.
6. **Build comparisons, creative, references, and rationale** from the same
   evidence.
7. **Run the hard grounding check** before emitting the plan. A plan is rejected
   if a funded placement lacks outcome, secondary, or binding-cap support; if a
   comparison or creative source is uncited; or if the rationale does not name
   each funded ad and region.
8. **Run the independent evaluator** on the scored batch.

## Models

### Deterministic core

No model is needed for the following:

- intent parsing;
- evidence assembly;
- temporal confirmation status;
- primary and secondary metrics;
- eligibility and cap resolution;
- allocation;
- completed-comparison reconstruction;
- creative recommendation selection;
- evidence references;
- rationale;
- independent evaluation;
- quality scoring.

Given the same release pack and request, these steps produce the same values.

### Optional model gateway

The optional gateway is configured by environment variables and is off unless a
key is present or explicitly enabled. It may be used for:

- an image description used in the creative `reference` text;
- a validated rewrite of the creative `proposed_change` and `reason` prose.

A model rewrite is accepted only when it keeps the same ad, element, reference,
and source ID, uses only numbers already present in the input, contains no
unknown ad ID, no internal snake_case field name, no unbalanced quotation, and
the requested surface, and passes length limits. Otherwise the deterministic
wording is kept. The submitted run used Groq `openai/gpt-oss-20b` with low
reasoning effort, `max_tokens=500`, JSON mode, a disk cache, and a deterministic
fallback on any validation or provider failure. The usage report records 110
successful calls and 87,419 total tokens for this run.

It is not allowed to:

- add or remove eligible scopes;
- change delivery, outcome, or secondary records;
- change a cap or an allocation amount;
- change the reported metric values;
- bypass the grounding check.

With no key, or with `--no-llm`, no hosted call is made and the same scored
numbers are produced with deterministic prose. See [API and Groq](#api-and-groq)
for the submitted setup and the offline fallback.

## Exact thresholds and constants

| Constant | Value | Where it is used |
| --- | ---: | --- |
| Money tolerance | `$0.011` | Budget reconciliation, cap binding, amount exactness |
| Metric comparison tolerance | `0.02` | Evaluator and quality metric-value checks |
| Decimal rounding | `2` places | Allocations, spend, unallocated budget |
| Percentage rounding in reports | `2` places | Secondary rates, audit margins, intervals |
| Low outcome count flag | `< 5` | Decision audit |
| Low observed spend flag | `< $50` | Decision audit |
| Secondary near-limit flag | margin `<= 2` percentage points | Decision audit |
| Single-delivery flag | `<= 1` delivery | Decision audit |
| Wilson interval confidence | `95%` (`z = 1.96`) | Decision audit only |
| Creative snippet limit | `180` characters | Creative reference and reason fields |
| Copy reference limit | `160` characters | Creative copy reference |
| Image reason copy limit | `90` characters | Creative image reason |
| CTA snippet limit | `60` characters | Evidence detail |
| Peer concept limit | `140` characters | Peer creative reference |
| Creative action-to-surface window | `80` characters | Intent parser |
| Production batch ceiling | `500` | CLI/API default |

### Temporal rules

- A delivery is usable only when its delivery date is on or before `as_of`.
- An outcome report is usable only when its `reported_on` date is on or before
  `as_of`.
- For each delivery, the latest qualifying outcome snapshot is chosen, preferring
  the true `outcome` stage, then the latest report date.
- An outcome is pending if its count is missing or its settlement date is after
  `as_of`.
- A secondary report is pending if its numerator is missing, its denominator is
  zero/missing, or its settlement date is after `as_of`.
- The secondary value is `100 * numerator / denominator`, not an average of
  percentages.

### Cap rules

- Effective cap = the tighter of the scope maximum spend and the latest approved
  ad-specific limit.
- Ad-limit rows whose reason contains `not approved` or `next-cycle` are ignored.
- A zero-cap scope is reported in decision metrics but cannot receive budget.
- An allocation at a binding cap cites the scope or ad-limit record that binds.

### Evidence-reference policy

The reference policy is claim-scoped and precision-first:

- cite the request context for every plan;
- cite outcome reports that support a confirmed outcome claim;
- cite secondary reports that support the secondary claim;
- cite the scope or ad-limit record only when it binds the allocation;
- cite delivery records only for an unsettled alternative the question asks
  about, or a delivery-level investigation;
- cite comparison IDs and creative source IDs when used;
- cite the target ad for an unallocated creative test when needed.

This is why evidence-source precision is high while recall is lower: the plan
does not inflate provenance with every record in the case.

## Evaluation tiers

There is no hidden training set and no trained model. The equivalent of
train/test/production is defined transparently below.

### Development or "training" tier

- Data: the 37 worked sample plans.
- Purpose: rule design, regression, and error analysis.
- Metrics: allocation-set F1, exactness, amount error, metric accuracy,
  comparison/creative coverage, and evidence-source P/R/F1.
- This is **in-sample**. It is not a generalization estimate.

Current results:

| Check | Result |
| --- | ---: |
| Funded-placement micro-F1 | `100.00%` |
| Funded-vs-unfunded candidate accuracy | `100.00%` |
| Exact allocation-set match | `37/37` |
| Exact allocation amount | `59/59` |
| Allocation amount MAE | `$0.00` |
| Exact unallocated budget | `37/37` |
| Primary status/value accuracy | `100.00%` |
| Secondary status/value/limit accuracy | `100.00%` |
| Completed-comparison ID F1 | `100.00%` |
| Creative target, surface, and wording F1 | `100.00%` |
| Evidence-source precision | `100.00%` |
| Evidence-source recall | `85.51%` |
| Evidence-source F1 | `92.19%` |

### Testing or regression tier

- 29 automated tests.
- Covers all 37 sample allocations, amounts, unallocated budgets, and decision
  metrics.
- Covers request/plan validation, batch isolation, atomic output writing,
  readiness, HTTP auth, health, case, plan, scenario, and batch behavior.
- Covers the hard grounding check and decision audit.
- Includes an independent evaluator that recomputes evidence and metrics rather
  than trusting the generated plan.

### Production tier

- Data: 500 scored requests.
- No public gold labels, so no accuracy or F1 is claimed.
- Measured instead:
  - contract validity;
  - unique case coverage;
  - budget reconciliation;
  - eligible scope and cap compliance;
  - independent evaluator pass rate.

Current full-run result:

| Check | Result |
| --- | ---: |
| Cases | `500` |
| Unique case IDs | `500/500` |
| Contract-valid plans | `500/500` |
| Budget reconciliation | `500/500` |
| Independent evaluator | `500/500` |
| Allocations | `597` |
| Decision metrics | `1,107` |
| Creative recommendations | `194` |
| Comparisons | `197` |
| Evidence references | `3,549` |
| Requested budget | `$70,136` |
| Allocated | `$63,730` |
| Unallocated | `$6,406` |
| Submitted CSV size | `1,532,133` bytes |
| Submitted CSV SHA-256 | `F7FCF91F29C4D34022F0558D15B1032FEE0C90C3452317DC588E84B3327B92B5` |

## Trade-offs

| Decision | Chosen | Rejected alternative | Why |
| --- | --- | --- | --- |
| Decision engine | Deterministic rules | LLM-driven allocation | Numeric contract, reproducibility, auditability |
| Evidence references | Claim-scoped precision-first | Cite every case record | Fewer unsupported or noisy claims; matches prior feedback |
| Creative labels | Question-aware labels | One fixed label per surface | Matches the requested edit without changing allocation |
| Allocation | Greedy cap-aware fill | Global black-box optimizer | Sparse observational data; no reliable response curves |
| Unspent budget | Leave unallocated | Extrapolate beyond observed spend | Avoids inventing delivery or compliance evidence |
| Comparisons | Reconstruct only recorded arms | Infer a causal winner from many changes | Design may not isolate one element |
| Models | Optional Groq prose | LLM-driven allocation | Creative language improves while numbers stay reproducible and auditable |
| Orchestration | Single bounded pipeline | Multi-agent workflow | No benefit for a fixed request-to-plan contract |
| Production claim | Compliance, not hidden accuracy | Call full-run output "accuracy" | Hidden labels are unavailable |

## API and Groq

### Submitted path: Groq creative prose

The submitted CSV was generated with Groq through the OpenAI-compatible API:

```powershell
$env:ORCHESTRATE_LLM_ENABLED = "auto"
$env:ORCHESTRATE_LLM_PROVIDER = "groq"
$env:ORCHESTRATE_API_KEY = "<your-groq-key>"
$env:ORCHESTRATE_LLM_BASE_URL = "https://api.groq.com/openai/v1"
$env:ORCHESTRATE_LLM_MODEL = "openai/gpt-oss-20b"
python code/main.py --quality
```

The key is supplied at runtime and is not in `code.zip`. Model output is
validated and cached. A provider outage, rate limit, timeout, invalid JSON, or
failed numeric/surface check falls back to deterministic prose without changing
the allocation.

### Offline fallback: no key

```powershell
python code/main.py --no-llm --quality
```

This uses no key and no network call. It produces the same allocations, metric
values, comparisons, evidence source IDs, and creative element labels. Only the
creative prose differs from the submitted model-backed CSV.

## Reproduction

```powershell
python -m ruff check code
python -m pytest code/tests -q
python code/main.py --quality
```

This regenerates:

- `output.csv`;
- `code/evaluation/evaluation.md`;
- `code/evaluation/usage_report.md`;
- `code/evaluation/quality_metrics.md`.
