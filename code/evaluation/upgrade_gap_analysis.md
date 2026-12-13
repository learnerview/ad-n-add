# Engineering Upgrade Gap Analysis

**Repository:** `hackerrank-orchestrate-december26-main`  
**Baseline:** `eeb07d510caa56f87d82c58d6af177aeea6e894b`  
**Audit date:** 2026-12-13  
**Scope:** current Python implementation, SQLite/CSV data contracts, ML artifacts, tests, generated output, and packaging.

## 1. Executive summary

The repository has a sound deterministic evidence and contract layer. It is not yet the requested intelligent decision system:

- request understanding is a regex classifier with no confidence, ambiguity handling, or structured LLM path;
- the pipeline is a fixed sequence, and creative/comparison evidence is built after the budget decision;
- completed experiments are reconstructed with phrase tables and lack statistical effect estimates;
- creative analysis resolves file extensions and copy strings but does not inspect image pixels or video frames;
- the ML model is a validated historical outcome estimator but is not used for decisions, and no incremental-response model is identified by the data;
- allocation is a historical-efficiency greedy fill with no explicit optimizer or uncertainty policy;
- there is no decision critic with blocking authority;
- evidence references are record-level, not claim-level;
- the evaluator does not independently verify comparison arm values or proposed-test semantics.

The workspace also contains an incomplete Phase 2 follow-up that centralizes media parsing and improves intent/deadline handling. Those edits are folded into Stage 1 rather than discarded.

## 2. Current architecture

```text
CSV/HTTP/CLI
  -> PlanningService
     -> AgentPipeline
        -> IntentParser (regex)
        -> EvidenceBuilder -> MetricEngine -> DataStore
        -> AllocationPolicy (greedy / reservation)
        -> CreativeBuilder (template + optional text/vision model)
        -> ComparisonBuilder (phrase-derived dimensions)
        -> decision metrics
        -> EvidenceRefBuilder (record-level)
        -> rationale
        -> grounding assertion
        -> decision audit (trace only)
     -> Evaluator (recomputes raw values, reuses IntentParser)
     -> Quality (sample gold diagnostics)
```

The order is fixed in `code/orchestrate/pipeline.py`. Allocation does not see completed experiments, creative observations, predictions, or critic findings.

## 3. Gap register

### G1. Typed contracts are incomplete

- **Existing:** `domain.py` has immutable request/evidence/allocation objects, but agent intent, predictions, observations, experiment differences, decisions, and critic issues are loose dictionaries or absent.
- **Insufficient:** Agents cannot exchange validated structured objects; model output can bypass field validation.
- **Replacement:** Add `contracts.py` with `RequestIntent`, `ExecutionContext`, `EvidenceInventory`, `EvidenceClaim`, `CreativeObservation`, `ExperimentDifference`, `PredictionResult`, `DecisionProposal`, `DecisionIssue`, and `ValidationResult`, each with `to_dict`/validation helpers.
- **Files:** `orchestrate/contracts.py`, `domain.py`, `intent.py`, `pipeline.py`, `evaluator.py`.
- **Dependencies:** standard library only.
- **Tests:** serialization, invalid field rejection, missing-vs-zero distinction.
- **Data-safe:** yes.

### G2. Regex-only request understanding

- **Existing:** `IntentParser` uses `_PROPOSAL`, `_CREATIVE`, price/fee/deadline regexes. Current workspace edits improve fee/date/creative coverage.
- **Insufficient:** no confidence, ambiguity list, paraphrases, contradictory constraints, or structured LLM extraction; deterministic flags can suppress valid asks.
- **Replacement:** Preserve regex as fallback and critical financial parser. Add `StructuredIntentParser` with a strict JSON schema, provider abstraction, field-by-field validation, date/currency normalization, and confidence. Invoke the model only for low-confidence or ambiguous requests.
- **Files:** `intent.py`, `ports.py`, `llm.py`, `infrastructure/container.py`.
- **Dependencies:** existing `ModelGateway`.
- **Tests:** paraphrases, contradictory requests, unusual dates, invalid provider JSON, fallback parity.
- **Data-safe:** yes; IDs and financial limits remain validated against the request.

### G3. Fixed pipeline instead of conditional orchestration

- **Existing:** all builders run in a fixed order; comparisons/creative run after allocation.
- **Insufficient:** no request-specific investigation, shared context, bounded iteration, or trace of why tools ran.
- **Replacement:** Add an `Orchestrator` with a typed `ExecutionContext`. Agents are invoked conditionally: research/decision always; creative only when requested; experiment analysis when A/B or proposal evidence exists; prediction only for supported diagnostic contexts; critic always before finalization. Preserve the safe fallback.
- **Files:** `orchestrator.py`, `pipeline.py`, `contracts.py`, `infrastructure/container.py`.
- **Dependencies:** none new.
- **Tests:** conditional invocation, bounded steps, provider failure, allocation unaffected by narrative.
- **Data-safe:** yes if the optimizer remains the only numeric allocation authority.

### G4. Completed experiments use phrase tables

- **Existing:** `ComparisonBuilder._change_elements` and `_held_fixed` parse `changed_element`/`held_fixed` strings; arm values exist but no uncertainty, randomization status, sample size, or structured diff.
- **Insufficient:** no source-record dimension reconstruction; multiple changes can be misattributed; no statistical effect interval; evaluator does not verify arm values.
- **Replacement:** Add `experiment.py`: reconstruct each arm from ads, copy, CTA, media, scope dimensions, delivery dates, spend, primary, secondary, report IDs. Produce `ExperimentDifference` with changed/held/unknown dimensions, assignment method, sample sizes, risk difference, interval, and limitations. Use binomial normal/Wilson calculations only when denominators are valid.
- **Files:** `experiment.py`, `comparisons.py`, `evaluator.py`, `refs.py`.
- **Dependencies:** standard library (`math`, `statistics`).
- **Tests:** isolated vs multi-change, unknown dims, incomplete arms, zero denominators, arm value parity, no significance claim without calculation.
- **Data-safe:** yes; limitations are explicit.

### G5. Proposed experiments lack feasibility semantics

- **Existing:** proposed tests add arms, varied/held fields, budget fit, and a date comparison.
- **Insufficient:** no required sample size/duration, no explicit unknown, no delivery/reporting delay reconstruction, and the current workspace still emits the old `timing_feasible` key.
- **Replacement:** Emit `fits_deadline` with `required_reporting_days`, `timing_status` (`feasible`/`infeasible`/`unknown`), and note. Use actual secondary report windows for the target metric when available; otherwise return unknown. Keep `estimated_cost_usd`, `available_for_test_usd`, `fits_budget`.
- **Files:** `comparisons.py`, `intent.py`, `temporal.py`, `evaluator.py`.
- **Dependencies:** none.
- **Tests:** result vs start deadlines, missing window, infeasible window, fee parsing, budget equality.
- **Data-safe:** yes; unknown is not coerced to feasible.

### G6. Creative intelligence is not multimodal

- **Existing:** extension resolution, copy snippets, video segment metrics, optional image description.
- **Insufficient:** no image pixel inspection, no video metadata/frame/scene inspection, no structured observation object, no timestamped CTA/scene evidence, and requested surfaces can silently switch or fall back to copy.
- **Replacement:** Add `creative_inspection.py` and a provider port. Offline inspection uses Pillow for images (dimensions, format, brightness/contrast/color) and OpenCV for video metadata/adaptive frames if available; otherwise reports `unavailable`. A vision-capable provider can return strict `CreativeObservation` JSON. Observations remain diagnostics and never become fabricated performance claims. Bind recommendations to actual assets and preserve requested surface where the asset supports it.
- **Files:** `creative.py`, `creative_inspection.py`, `ports.py`, `llm.py`, `refs.py`.
- **Dependencies:** optional `Pillow`, optional `opencv-python-headless`; core planner remains standard-library-only.
- **Tests:** all supported extensions, multi-asset paths, image observations, missing codec/provider, no invented attributes.
- **Data-safe:** yes; unavailable analysis is explicit.

### G7. ML is validated but not decision-integrated

- **Existing:** Poisson gradient boosting, campaign/case/temporal holdouts, conformal intervals, secondary baselines, response-curve caveat.
- **Insufficient:** missing calibration/error breakdowns and explicit prediction-result metadata; model output cannot be used for allocation, correctly, because it is not incremental response.
- **Replacement:** Keep the model diagnostic. Add `PredictionResult`, calibration/error by campaign/spend/placement, feature-support and extrapolation flags, and an explicit `incremental_response_identified=false`. Do not feed predictions into budget decisions.
- **Files:** `ml/prediction.py`, `ml/training.py`, `ml/validation.py`, `contracts.py`, reports.
- **Dependencies:** existing ML extras.
- **Tests:** future-report invariance already exists; add metadata/support checks and model-use guard.
- **Data-safe:** yes; no causal claim.

### G8. Greedy allocation instead of an optimizer

- **Existing:** `GreedyAllocator` sorts historical efficiency and fills caps; `ReservationAllocator` picks one option.
- **Insufficient:** no explicit optimization contract, uncertainty/risk policy, binding-constraint record, cold-start handling, or benchmark.
- **Replacement:** Add `optimizer.py` with a `ConstrainedAllocator` behind the existing port. For the supported piecewise-linear historical model it solves the same budget/cap problem deterministically and returns binding constraints and evidence class. Apply a conservative uncertainty penalty only when a validated lower bound exists. Keep the greedy implementation as a benchmark/fallback, not the only strategy. Do not invent marginal returns.
- **Files:** `optimizer.py`, `allocator.py`, `pipeline.py`, tests.
- **Dependencies:** standard library; optional scipy only if a future nonlinear model is justified.
- **Tests:** synthetic optimum, caps, shared scope capacity, zero/insufficient evidence, budget reconciliation.
- **Data-safe:** yes; defaults preserve current supported behavior.

### G9. No blocking critic

- **Existing:** `decision_audit.py` is trace-only; `grounding.py` checks IDs/numbers.
- **Insufficient:** no structured severity, no blocking of ineligible/cap-breaking/unsupported proposals.
- **Replacement:** Add `critic.py` returning `DecisionIssue`s. Critical issues block finalization or force removal of the unsupported non-financial proposal; allocation issues raise a typed error for the fallback path. Warnings enter the trace and rationale.
- **Files:** `critic.py`, `pipeline.py`, `contracts.py`.
- **Dependencies:** none.
- **Tests:** severity mapping, critical allocation block, warning retention, creative/test issue handling.
- **Data-safe:** yes.

### G10. Record-level provenance only

- **Existing:** refs cite source IDs and prose details; evaluator checks source existence.
- **Insufficient:** no claim IDs, claim types, observed values, cutoff, or calculation links; source existence is not semantic support.
- **Replacement:** Add internal `EvidenceClaim` records for allocation, metric, creative, experiment, and proposed-test claims. Serialize concise claim metadata in refs where compatible, and retain full claims in the trace. Evaluator verifies source eligibility, target relevance, and claimed numeric values.
- **Files:** `refs.py`, `contracts.py`, `evaluator.py`, `pipeline.py`.
- **Dependencies:** none.
- **Tests:** source relevance, cutoff, numeric claim mismatch, creative target mismatch.
- **Data-safe:** yes.

### G11. Evaluator completeness gaps

- **Existing:** raw metric recomputation, missing/duplicate plan checks, creative surface check, proposal budget check.
- **Insufficient:** no comparison arm reconstruction/value checks, no statistical claim check, no proposal deadline field enforcement, no claim-level relevance, no semantic creative/element overlap.
- **Replacement:** Add independent arm reconstruction, proposal cost/deadline validation, claim-source relevance, and surface-category overlap checks. Preserve independent raw metric calculations.
- **Files:** `evaluator.py`, `experiment.py`, `media.py`.
- **Dependencies:** none.
- **Tests:** tampered arm spend/outcomes/secondary, wrong comparison arms, bad `fits_deadline`, mismatched creative surface, missing refs.
- **Data-safe:** yes.

### G12. Defects inherited from the previous phase

- Scope headroom double counting in rationale.
- Comparison `_arm_contribution` precedence differs from evidence contribution.
- Proposed `held_fixed` can overlap `varied` by surface category.
- Pending arms produce “None qualifying outcomes”.
- Media handling is duplicated and incomplete.
- Mixed secondary reporting windows are not guarded.
- Request understanding misses explicit test/creative asks.
- Artifact metadata lacks provenance hashes.

**Replacement:** Fix in Stage 1 with regression tests. The workspace edits already centralize media paths and improve intent/date parsing; they must be completed and verified.

## 4. Data limitations that constrain the design

- No within-cell spend variation: incremental spend response is not causally identified.
- 30 synthetic campaigns: no production generalization claim.
- 98 completed comparisons across 500 cases; video segments for 270 deliveries.
- A/B and peer evidence are sparse and not uniformly randomized.
- `settles_on` is sparse; settlement cannot rely on it alone.
- Reporting windows vary by metric and delivery.
- Media inventory is 60 JPG and 28 MP4 files; no other formats are present, but the code should support the documented formats.
- No audio transcript source; audio claims must remain unavailable.
- Hidden scored labels are unavailable; only evaluator consistency and sample-gold diagnostics are measurable.

## 5. Implementation order

1. **Stage 1 — contracts and correctness:** typed contracts, media helper, intent/deadline/fee fixes, contribution precedence, held/varied overlap, pending findings, rationale capacity, evaluator arm/proposal checks, artifact provenance.
2. **Stage 2 — experiment intelligence:** structured differences and statistical intervals, integrate into comparisons and evaluator.
3. **Stage 3 — creative intelligence:** actual image/video inspection behind optional interfaces; structured observations; preserve limitations.
4. **Stage 4 — ML validation:** calibration and error breakdowns, prediction metadata; keep decisions disconnected from causal claims.
5. **Stage 5 — optimization:** constrained allocator with binding constraints and benchmark against greedy.
6. **Stage 6 — orchestration and critic:** typed execution context, conditional agents, blocking critic, trace.
7. **Stage 7 — full run and reports:** tests, lint, 500-case output/evaluator, usage/cost report, implementation report, clean packaging.

## 6. Acceptance gates

- Existing regressions remain green.
- No post-cutoff evidence reaches labels, plans, or evaluator checks.
- Every scored case has one verdict.
- Allocation respects budget, eligibility, ad caps, scope caps, and secondary limits.
- Proposed tests report honest budget and deadline feasibility, including unknown.
- Creative claims point to the actual target asset; unavailable modalities are named.
- No causal/marginal claim is made from observational history.
- Reports distinguish implemented, tested, and deliberately unsupported features.
