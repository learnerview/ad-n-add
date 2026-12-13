# Stage 0 Architecture Audit

**Repository:** `learnerview/ad-n-add`  
**Commit audited:** `6b7a306` (`fix: harden temporal evaluation and complete dependencies`)  
**Audit date:** 2026-12-13  
**Scope:** every Python module under `code/`, all tests and interfaces, the SQLite/CSV schemas and relationships, campaign/media inventory, generated reports, and the documented decision path.

## 1. Executive verdict

The current repository is a well-engineered deterministic evidence pipeline, not a campaign decision system in the sense required for the upgrade.

The strongest parts should be retained:

- SQLite/CSV ingestion and source relationships;
- cutoff-aware delivery/report selection;
- eligibility, spend-cap, budget, and secondary-limit enforcement;
- deterministic output serialization and contract checks;
- an evaluator that recomputes facts from source records;
- a narrow ports/application/infrastructure boundary.

The central decision layer should be replaced or substantially refactored:

- intent is a collection of regexes;
- candidates exist only when an ad/scope cell already has a delivery;
- allocation ranks observed historical efficiency and fills caps before comparison or creative evidence is built;
- comparisons and creatives are descriptive templates built after allocation;
- the optional model rewrites prose but makes no decision;
- no predictive model, causal estimator, uncertainty-aware policy, or constrained optimizer exists.

The data also imposes hard limits that must be stated explicitly:

- `(ad_id, scope_id)` cells have one delivery for 2,135 cells and two for 10; no cell has three or more;
- there is no within-cell spend variation, so a delivery-level dose-response curve cannot be identified causally;
- campaign and time are strongly confounded, so validation must be grouped by campaign and/or case;
- only 96 of 500 scored cases contain a completed A/B comparison and only 26 contain video-segment evidence;
- 398 of 500 scored cases have neither A/B nor video evidence;
- 167 `(delivery_id, event)` outcome groups are restated, mostly downward, and 62 resolve from NULL;
- 53 scored cases have post-cutoff outcome reports and 11 have post-cutoff secondary reports, so cutoff enforcement is mandatory.

## 2. Current execution path

Actual order is fixed in `code/orchestrate/pipeline.py:38-70`.

| Step | Operation | Code | Consequence |
| --- | --- | --- | --- |
| 1 | Parse the question into intent flags | `intent.py:74-114` | Regexes decide creative/test/reservation behavior |
| 2 | Build eligible candidates and metrics | `evidence.py:28-112` | Candidates require an existing delivery for the ad/scope cell |
| 3 | Select allocation policy | `allocator.py:71-74` | Greedy, or full-budget reservation |
| 4 | Allocate budget | `allocator.py:23-47` | Sort by historical efficiency and fill caps |
| 5 | Build creative recommendation | `creative.py:26-58` | Runs after allocation; cannot change money |
| 6 | Build comparisons | `comparisons.py:40-88` | Runs after allocation; cannot change money |
| 7 | Build decision metrics | `pipeline.py:73-100` | Describes candidates, funded first |
| 8 | Build evidence refs | `refs.py:17-133` | Describes the already-decided plan |
| 9 | Build rationale | `rationale.py:7-91` | Explains the already-decided plan |
| 10 | Grounding assertion | `grounding.py:11-88` | Syntactic ID/number/quote checks |
| 11 | Evaluation/reporting | `evaluator.py`, `quality.py` | Checks consistency and contracts |

Two structural facts follow:

1. **Allocation precedes all comparison evidence** (`pipeline.py:42-46`). A completed test cannot affect which placement is funded or by how much.
2. **Allocation precedes creative evidence** (`pipeline.py:43-46`). The creative recommendation cannot change the funded ad or surface.

The module docstring in `pipeline.py` describes a different order (`metrics -> creative -> comparisons`), while the code builds creative and comparisons before decision metrics. This is a documentation defect, not just a wording issue.

## 3. Dependency and responsibility map

```text
CSV / HTTP / CLI
    -> application.service.PlanningService
        -> pipeline.AgentPipeline
            -> IntentParser
            -> EvidenceBuilder -> EvidenceCatalog (DataStore)
            -> AllocationPolicy -> GreedyAllocator / ReservationAllocator
            -> CreativeBuilder -> optional ModelGateway
            -> ComparisonBuilder -> MetricEngine
            -> EvidenceRefBuilder
            -> rationale.build_rationale
            -> grounding.assert_grounded
            -> decision_audit.build_decision_audit (trace only)

Evaluator -> EvidenceCatalog + MetricEngine + IntentParser
Quality   -> generated plans + sample gold
```

The ports boundary in `code/orchestrate/ports.py` is useful and should be retained. The main architectural weakness is not dependency coupling; it is that the strategy layer has no explicit decision context beyond a few regex flags and observed efficiency.

## 4. File-by-file assessment

| File | Current responsibility | Assessment | Action |
| --- | --- | --- | --- |
| `domain.py` | Frozen request, scope, ad, delivery, report, candidate, allocation, plan values | Good data model; `Candidate.fundable` encodes a policy decision inside a value object | Retain, then move policy out |
| `ports.py` | Protocols for catalog, parser, builders, policy, evaluator, model | Clean dependency inversion | Retain |
| `repositories.py` | CSV/SQLite loading and accessors | Single loader, but two `Request` constructors exist | Refactor |
| `temporal.py` | Date parsing and cutoff comparisons | Unparseable/missing dates silently become false and disappear | Refactor to explicit invalid/unknown behavior |
| `metrics.py` | Outcome/secondary snapshot selection and primary formulas | Correct core, but restatements, partial windows, windows, and operators are weak | Refactor |
| `evidence.py` | Eligible scopes, campaign ads, deliveries, caps, contribution, efficiency | Candidate construction excludes all cold-start cells; efficiency is historical average | Refactor candidate creation; replace efficiency semantics |
| `intent.py` | Regex classification of creative/test/reservation and prices/dates | Overfit to question wording; no confidence or typed ask | Replace |
| `allocator.py` | Greedy cap fill; full-budget reservation | No marginal return, uncertainty, comparison evidence, or portfolio optimization | Replace |
| `comparisons.py` | Completed arms and proposed tests | Phrase tables infer `varied`/`held_fixed`; proposal may target a different ad than creative rec | Replace/refactor |
| `creative.py` | Surface detection, ad focus, copy/image/video/peer recommendation, optional model prose | Surface is chosen from question before the ad; fallbacks can choose an ad without the requested asset | Refactor |
| `refs.py` | Claim-scoped source assembly | Treats request itself as evidence; dedupes by bare source id; emits refs for all candidates | Refactor |
| `rationale.py` | Two-branch explanation for unallocated budget | `_cap_bound` is near-tautological and can state a false cause | Replace |
| `grounding.py` | Syntactic pre-emit assertions | Does not verify semantic support, surface/media match, or arm consistency | Refactor |
| `decision_audit.py` | Trace-only intervals and risk flags | Useful diagnostics, but thresholds are hardcoded and it has no consumer | Keep out of decision path |
| `quality.py` | Sample-gold metrics and full-run summary | Strong allocation regression; does not score comparison semantics, creative grounding, or rationale | Refactor |
| `evaluator.py` | Per-case evidence/reasoning/decision checks | Recomputes values but reuses production `MetricEngine` and `IntentParser`; no arm-result or semantic creative checks | Refactor |
| `application/service.py` | Plan, batch, fallback, case reads, evaluation | Fallback emits empty decision metrics and can be written despite validation rules | Retain/refactor |
| `application/validation.py` | Request and plan invariants | Weaker than evaluator and output contract | Refactor |
| `infrastructure/container.py` | Composition root | Sound | Retain |
| `infrastructure/dataset.py` | Readiness, file list, fingerprint | Sound for immutable release pack | Retain |
| `infrastructure/logging.py` | JSON/text logs, request IDs | Sound | Retain |
| `interfaces/cli.py` | Batch/sample/check/quality runner | Writes after failures and exits 0; quality label can be wrong for sample/limited runs | Refactor |
| `interfaces/api.py` | FastAPI transport, auth, readiness, case/plan routes | Thin and useful; campaign override can decouple ads from case scopes | Retain/refactor |
| `llm.py` | Optional text/vision provider calls, cache, fallback | No decision authority; retries/cache/metering need hardening | Retain with fixes |
| `usage.py` | Token/cost accounting and report | Unpriced model now reported honestly, but pricing substring order and failed-attempt accounting remain wrong | Refactor |
| `config.py` | Environment and path configuration | Mutates `os.environ` from `.env`; cwd-relative cache default | Refactor |
| `io_utils.py` | Request CSV read and atomic output write | Atomic writer is good; request construction duplicates repository logic | Refactor |
| `docs/*`, `README.md`, reports | Architecture, methodology, scoring, governance | Several claims are stale versus code/artifacts | Regenerate after migration |

## 5. Fact, heuristic, and strategy boundary

### Facts and constraints that should remain deterministic

- scope eligibility (`domain.py`, `repositories.py`);
- cutoff filtering (`temporal.py`);
- deliverable rows, settled rows, and metric construction (`metrics.py`);
- spend sums, scope/ad caps, budget reconciliation (`evidence.py`, `allocator.py`, evaluator);
- source provenance and output schema;
- independent verification.

### Strategy currently hidden inside deterministic code

| Decision | Current source | Problem |
| --- | --- | --- |
| Does the client want creative/test/reservation help? | `intent.py` regexes | Unseen wording can be misclassified |
| Which creative surface? | `creative.py:62-72` question keywords | Surface is not chosen from the ad's actual asset |
| Which ad? | `creative.py:74-98` allocation/rank/fallback | Can choose an ad with no matching asset |
| Which element changes? | `comparisons.py:275-313` phrase table | Dataset-specific phrase matching |
| What stays fixed? | `comparisons.py:316-337` defaults | Not derived from recorded design |
| Which placements get money? | `allocator.py:29-46` historical efficiency | No incremental response or uncertainty |
| Why is money unallocated? | `rationale.py:59-70` | Canned cause can be false |

These are policy decisions and must become explicit, testable, and evidence-driven rather than hidden in templates.

## 6. Data and schema audit

### 6.1 Corpus

| Entity | Count |
| --- | ---: |
| Scored requests | 500 |
| Worked sample requests | 37 |
| Campaigns | 30 |
| Brands | 40 (30 client + 10 peer) |
| Ads | 221 (207 campaign, 14 peer) |
| Scopes | 1,239 (726 eligible, 468 ineligible, 45 peer) |
| Deliveries | 2,155 |
| Outcome report rows | 4,571 (2,289 funnel, 2,282 outcome) |
| Secondary report rows | 2,193 |
| A/B comparison rows | 210, representing 98 comparisons |
| Video segment rows | 594, representing 270 deliveries |
| Ad limit rows | 792 |

All SQLite tables have primary keys and unique constraints but no declared foreign keys. The logical join paths are clean: `case_id -> case_scopes.scope_id -> delivery_report.scope_id`, `delivery_report.delivery_id -> outcome/secondary/ab/video`, and `delivery_report.ad_id -> ads.ad_id -> campaign_id`.

### 6.2 Key cardinalities

- `(ad_id, scope_id)` cells: 2,135 with one delivery, 10 with two, none with three or more.
- Deliveries per scope: 1–5, average 1.74.
- Deliveries per campaign: 62–84.
- Scopes per campaign: 36–55.
- 431/500 scored cases contain a same-scope contrast between at least two ads.
- 324/500 cases have all deliveries on one day; median block span is 0 days, maximum 28.
- 96/500 cases contain a completed A/B comparison; 26 contain video segments; 398 have neither.

### 6.3 Date / leakage findings

- Delivery dates: 2025-02-18 to 2026-12-09.
- `as_of`: 2026-01-13 to 2026-12-20, with a minimum 6-day gap after the last delivery in each case.
- 54 outcome-report rows in 53 scored cases have `reported_on > as_of`.
- 11 secondary-report rows in 11 scored cases have `reported_on > as_of`.
- 62 outcome rows are NULL pending snapshots; 167 `(delivery_id, event)` groups are restated.
- Restatements are predominantly downward: among distinguishable revisions, 104 decrease, 1 increases, and 62 resolve from NULL to a value.
- `settles_on` is present on only 62 outcome rows and 77 secondary rows, so confirmation status cannot rely on settlement metadata alone.
- No scored delivery has `delivery_date > as_of` in the current snapshot.

### 6.4 Reporting/evidence availability

- 2,113/2,155 deliveries have an outcome-stage row.
- 2,096/2,155 deliveries have a secondary report.
- 270 deliveries have video segments; 633 video deliveries have none.
- 14 peer ads / 45 peer deliveries are available; this is too small for a peer model.
- 8 ads have no media file; 18 have no CTA; 3 have no copy.
- Ad limits are versioned by `(ad_id, scope_id, effective_on, reported_on)`; `remaining_capacity` is populated on only 18 rows.

### 6.5 Modeling feasibility

**Supported without claiming causality:**

- delivery-level qualifying-outcome count or rate;
- spend per outcome;
- secondary-rate pass/fail or probability;
- within-scope, same-day ad contrasts;
- campaign-grouped and case-grouped generalization tests.

**Not supported:**

- within-cell response curves or elasticity;
- causal uplift from observational spend;
- a reliable global portfolio response curve from this dataset alone;
- industry generalization claims from 30 synthetic campaigns.

Spend and outcomes are strongly associated across deliveries, but spend is endogenous and correlated with delivery size. A cross-sectional curve would confound ad quality, placement, and audience scale. Any response model must be treated as a prior/decision aid with explicit uncertainty, not as identified causal elasticity.

### 6.6 Cold start

- Every scored case currently has at least one confirmed primary row.
- But a new campaign ad with no delivery by `as_of` cannot become a candidate.
- A cell with no confirmed secondary report cannot be funded.
- There is no mechanism to fund a measurement-building pilot except a proposed test, and proposed tests usually lack cost/timing fields.
- The current system therefore cannot distinguish “proven poor,” “insufficient evidence,” “no history,” and “promising but uncertain.”

## 7. Evaluator, tests, model, and interface audit

### 7.1 Tests

The working tree has 38 tests. The packaged `code.zip` is stale and omits `tests/test_audit_regressions.py`.

Strengths:

- 37 worked-sample allocation, amount, budget, metric, creative, and comparison-status regressions;
- temporal cutoff regressions for comparison arms and video delivery;
- duplicate/missing plan and malformed evaluator inputs;
- API auth/health/plan/batch behavior;
- atomic output writing and batch isolation.

Gaps:

- no out-of-sample or held-out decision evaluation;
- no independent metric oracle (evaluator reuses production `MetricEngine`);
- no comparison arm/finding semantic checks;
- no creative surface/media or reference grounding checks;
- no proposed-test deadline/cost feasibility checks;
- no clean-campaign generalization test;
- no cold-start allocation test;
- no model provider/cache/retry/prompt-injection tests.

### 7.2 Evaluator independence

The evaluator recomputes spend, caps, primary/secondary values, and many structural facts, but imports `MetricEngine` and `IntentParser` (`evaluator.py:17-20`, `46-47`, `186-187`, `369-370`, `554-575`). A defect in those production modules can pass both planner and evaluator. Its comparison checks verify IDs and arm names but not reported arm values or findings. The 500/500 result is consistency evidence, not independent accuracy evidence.

### 7.3 Model gateway

- No model makes eligibility, allocation, metric, comparison, or budget decisions.
- Text output is restricted to creative `proposed_change`/`reason` rewrites.
- Image descriptions can become the creative `reference`, so some output text is model-generated and not deterministic.
- Provider failures fall back to deterministic prose.
- Cache hits are recorded, but failures/retries are not metered.
- The current model-backed report records 8 successful calls, 120 cache hits, 177 provider failures, and unpriced cost; this contradicts stale README/docs claims of 110 calls and 87,419 tokens.
- Pricing lookup uses substring order, so `gpt-4o-mini` matches `gpt-4o`; unknown models are now reported honestly but known-model pricing can still be wrong.

### 7.4 Interfaces and packaging

- The CLI writes output even after fallback failures and returns 0.
- The fallback plan emits empty `decision_metrics`, which `validate_plan` and quality reject; the batch path bypasses validation.
- The API permits a `campaign_id` override while scopes remain case-scoped.
- The nested JSON response schema is not validated by FastAPI.
- `code.zip` is stale versus the working tree, omits the newest regression tests, and contains older reports.
- The documented output hash/size and test count are stale.
- Compose does not pass provider/model/base URL, so a Groq key can silently use OpenAI defaults.

## 8. Defect register

Severity: **S1** client-facing wrong content, **S2** wrong internal decision/computation, **S3** fragility/contract gap.

| ID | Severity | Finding | Evidence |
| --- | --- | --- | --- |
| A1 | S1 | Creative surface can disagree with the ad's actual asset; fallback can pick any ad | `creative.py:62-72`, `74-98`; 88/194 recommendations target a surface the ad does not have in current output |
| A2 | S1 | Proposed-test arms can describe a different ad than the creative element | `comparisons.py:213-240`; 10/101 proposals mix ad/element, 15 have no creative rec and default to “opening shot” |
| A3 | S1 | Rationale can name the wrong cause for unallocated budget | `rationale.py:59-70`, `94-103`; `case_429` claims caps despite a secondary-limit failure |
| A4 | S1 | Decision deadline is not used by any planning builder | `domain.py`, `repositories.py`, no consumer; 0/101 proposals include a deadline |
| A5 | S2 | Latest outcome snapshot silently wins over restatements | `metrics.py:35-49`; 167 revised groups |
| A6 | S2 | Partial-window primary discards settled counts | `metrics.py:40-49`; pending delivery can make a whole candidate unfundable |
| A7 | S2 | Secondary aggregation ignores `window_days` and metric definition/window matching | `metrics.py:53-107`; fields loaded but unused |
| A8 | S2 | Comparison arm contribution can diverge from evidence contribution | `comparisons.py` vs `evidence.py:136-148` |
| A9 | S2 | Evaluator reuses production metric/intent logic and cannot catch shared defects | `evaluator.py:17-20`, `46-47` |
| A10 | S2 | Evidence list counts the request itself and emits refs for every candidate | `refs.py:17-68` |
| A11 | S2 | Fallback plan violates the published decision-metric contract and is written | `service.py:145-165`, `cli.py:60-75` |
| A12 | S2 | API campaign override can pair one campaign's ads with another case's scopes | `api.py:45-71`, `validation.py:30-31` |
| A13 | S3 | Unknown dates are treated as false, hiding malformed evidence | `temporal.py`; no exception or explicit unknown status |
| A14 | S3 | Multi-asset `media_path` blobs are treated as one filename | `creative.py:100-120` |
| A15 | S3 | Quality headline is in-sample only and omits comparison/creative/rationale meaning | `quality.py:165-281` |
| A16 | S3 | Current model-backed report/docs disagree; packaged archive is stale | `code/evaluation/usage_report.md`, `README.md`, `code.zip` |
| A17 | S3 | Pricing substring order can misprice known models; failed attempts are unmetered | `usage.py:11-29`, `llm.py:32-50` |
| A18 | S3 | Image descriptions are unvalidated model output that can change a cited reference | `creative.py`; no numeric/URL/length/semantic validation |
| A19 | S3 | Two `Request` constructors duplicate parsing rules | `io_utils.py` and `repositories.py` |
| A20 | S3 | CLI quality section can label a sample/limited run as “Full scored run” | `cli.py:102-125`, `quality.py:379` |

The current evaluator's 500/500 pass should not be read as evidence that A1–A3 are correct; those claims are outside its semantic checks.

## 9. Retain / refactor / replace / remove

| Component | Decision | Reason |
| --- | --- | --- |
| `domain.py`, `ports.py` | Retain | Stable data and protocol boundaries |
| `repositories.py`, `infrastructure/container.py`, `dataset.py`, `logging.py` | Retain | Reliable ingestion/composition/logging |
| `temporal.py` | Refactor | Explicit invalid/unknown handling |
| `metrics.py` | Refactor | Make restatement, settlement, window, and operator rules explicit |
| `evidence.py` | Refactor | Keep fact assembly; separate candidate construction from policy; add cold-start candidates |
| `allocator.py` | Replace | Historical-efficiency fill is not a budget optimizer |
| `intent.py` | Replace | Typed ask with confidence/fallback, not regex-only classification |
| `comparisons.py` | Replace/refactor | Derive designs from AB records; bind proposal to same ad/element |
| `creative.py` | Refactor | Choose ad first, then surface; validate actual media; multimodal tools behind ports |
| `refs.py` | Refactor | Cite only used evidence; type+id identity; remove request-as-evidence |
| `rationale.py` | Replace | Derive causes from actual binding constraints |
| `grounding.py` | Refactor | Add semantic surface/reference/arm checks |
| `evaluator.py`, `quality.py` | Refactor | Independent metric oracle; comparison/creative/decision semantics |
| `decision_audit.py` | Keep out of path | Useful diagnostics, not policy |
| `llm.py`, `usage.py` | Retain with fixes | Gateway and metering are useful; harden validation/metering |
| `application/service.py`, `validation.py`, `interfaces/*` | Refactor | Contract/failure/transport correctness |
| Docs and generated artifacts | Regenerate | Current claims are stale |

## 10. Proposed migration interfaces

Stage 1+ should introduce explicit boundaries rather than hiding policy in templates:

```text
DecisionRequest
  typed ask: objective, budget, dates, limits, surface/target, test intent
  confidence / fallback reason

EvidenceSnapshot
  eligible candidates, historical deliveries, outcomes, secondary reports,
  caps, A/B designs, media, provenance, cutoff status

PredictionBundle
  outcome distribution, cost distribution, secondary risk,
  response curve / marginal return, uncertainty, feature/model version

CausalEvidence
  completed experiment design, arm effects, confidence,
  whether the design isolates an element, observational limitations

OptimizationRequest
  objective, budget, constraints, predicted response distributions,
  risk preference, evidence sufficiency thresholds

OptimizationResult
  selected placements, spend levels, unallocated budget,
  binding constraints, expected value/outcomes, uncertainty

DecisionTrace
  what was retrieved, what was predicted, what was optimized,
  which constraints bound, what would change the decision
```

The LLM orchestrator should choose investigations and produce explanations, but it must call typed tools and cannot write numeric decisions or bypass the optimizer.

## 11. Migration order and acceptance criteria

### Stage 0 — this audit

Acceptance: every module and data source classified; current behavior traced; defects and limitations documented; no rewrite started.

### Stage 1 — ML data and prediction foundation

- Build a reproducible delivery-level dataset with cutoff-safe features.
- Predict qualifying outcomes/rates, cost, and secondary risk.
- Compare simple baselines with gradient-boosted and partial-pooling approaches.
- Use campaign-grouped and temporal holdouts; report calibration, error, and uncertainty coverage.
- Test cold-start and missing-evidence behavior separately.
- Do not train on the 37 worked plans as outcome labels.
- Document that response curves are not causally identified from this dataset.

### Stage 2 — bounded agent orchestration

- One orchestrator with typed tools.
- Bounded steps/tool calls, retries, structured outputs, stop conditions.
- Tool selection driven by request and evidence gaps.
- No fabricated evidence or numeric forecasts.

### Stage 3 — prediction-driven optimization

- Replace historical-efficiency sorting.
- Optimize objective-specific value under budget, eligibility, caps, and secondary constraints.
- Model diminishing marginal returns only to the extent supported, with uncertainty.
- Leave unsupported/high-risk spend unallocated.
- Keep constraints independently testable.

### Stage 4 — experiment and causal analysis

- Reconstruct completed designs and arm effects with uncertainty.
- Distinguish causal isolation from observational comparison.
- Propose feasible tests with both-arm cost, fees, delivery/reporting time, and decision rules.

### Stage 5 — multimodal creative intelligence

- Inspect actual copy/images/video frames and segment metrics.
- Bind recommendations to the chosen ad and actual asset.
- Do not treat engagement as proof of qualifying outcomes.

### Stage 6 — independent evaluation

- Add an independent metric oracle.
- Verify comparison results and causal claims.
- Verify creative grounding and proposed-test feasibility.
- Verify agent tool use and unsupported assertions.
- Keep the 500-case contract/evaluator checks.

### Stage 7 — full challenge run

- Exactly 500 scored cases.
- Exact schema and JSON semantics.
- Eligibility, budget, cap, and secondary compliance.
- No post-cutoff evidence.
- One verdict per case.
- Honest model/token/cost reporting.
- Reproducible archive and clean extraction.

## 12. Known limitations and unresolved questions

1. The 37 worked plans are evaluation examples, not independent outcome labels.
2. The data has no within-cell spend variation, so no delivery-level causal response curve is identified.
3. Campaign and time are confounded; campaign-grouped and case-grouped validation are the defensible splits.
4. Peer evidence is too small for a peer-trained model and shares client `campaign_id`; peer filtering must use `ads.ad_source`.
5. `settles_on` is too sparse to be the sole confirmation rule.
6. Restatements need an explicit policy: latest snapshot, revision flag, or both.
7. `max_spend_usd` appears to be a per-booking ceiling, not a lifetime budget; 639 scopes have observed spend above it.
8. The data audit found 42 scored-case deliveries without a primary report and 31 cases with a pending primary row. The exact intended treatment of these rows must be decided and regression-tested in Stage 1.
9. The intended use of `remaining_capacity`, `window_days`, and `measurement_definition` is not documented in the data.
10. It is not yet decided whether completed A/B deliveries outside a case's eligible scopes are admissible evidence.
11. The sample-gold comparison `varied`/`held_fixed` semantics have not been exhaustively compared to generated plans.
12. No production generalization claim is possible from 30 synthetic campaigns.

## 13. Audit conclusion

The repository should not be rewritten from scratch. The ingestion, temporal, financial, provenance, and output-verification layers are valuable and should be preserved.

The intelligence layer must change:

- historical efficiency is evidence, not an incremental forecast;
- regex intent is not a general request interface;
- templates are not causal or creative reasoning;
- an LLM that only rewrites prose is not an agentic decision system;
- deterministic code must enforce facts and constraints, not pretend to be the strategy.

The next stage should build and validate the prediction foundation before any agent or optimizer is allowed to control budget. Until that foundation has honest holdout evidence, the existing deterministic plan remains the safe fallback.

## 14. Remediation status after Stage 1 and Phase 2

**Stage 1 (committed `b35b368`; Phase 1 corrections in this change set):**

- A/B, video, and ad-limit features are now filtered per delivery/scope `as_of` before aggregation.
- Outcome and secondary labels call the production `MetricEngine`; pending/partial snapshots remain unlabelled and status is retained.
- Historical outcome estimation is explicitly separated from future incremental allocation; post-delivery features are declared and the response curve no longer exposes a `marginal_outcomes` method.
- Secondary diagnostics include majority-class and constant-prior baselines; classifier use remains disabled for financial decisions.
- Tests cover label parity, future-report invariance, settlement/restatement, and partial windows.

**Phase 2 (highest-impact fixes in this change set):**

- Creative surface is resolved against the selected ad's real media asset.
- Proposed A/B tests use the creative recommendation's target ad, not the largest allocation.
- Zero/partial-budget rationale states the actual budget, evidence, limit, or cap cause.
- Proposed tests carry deadline feasibility fields checked against the request's cutoff and decision deadline.
- Contribution parsing is shared between evidence and comparison analysis.
- Creative evidence references include the observed segment metric or ad copy/CTA that supports the recommendation.
- The evaluator recomputes outcomes and secondary metrics from raw reports instead of calling `MetricEngine`; it also rejects creative surface/asset mismatches.

**Still later-stage:** independent comparison-arm value verification, marginal-return optimization, cold-start pilots, broader semantic evaluator checks, and the full submission regeneration.
