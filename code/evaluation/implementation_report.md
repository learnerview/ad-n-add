# Engineering Upgrade Implementation Report

**Repository:** `hackerrank-orchestrate-december26-main`  
**Baseline:** `eeb07d510caa56f87d82c58d6af177aeea6e894b`  
**Implementation date:** 2026-12-13  
**Runtime used for scored run:** deterministic offline planner (`--no-llm`)  

## 1. Outcome summary

The upgrade preserves the existing output contract, cutoff-safe metric engine, historical-efficiency allocation behavior, sample-gold parity, and independent evaluator. It adds typed execution context, source-derived experiment differences, measured media inspection, an exact constrained allocation solver, a blocking critic, and independent evaluator checks for comparison arms and proposed-test timing.

Verified evidence:

- `python -m pytest code/tests -q`: **63 passed**, one third-party Starlette deprecation warning.
- `python -m ruff check code`: **clean**.
- Sample worked cases: allocation, amounts, primary/secondary values, comparison status/count, creative presence/target/surface/wording all remain **100%**.
- `python code/main.py --no-llm --quality`: **500 plans**, 0 errors, independent evaluator **500/500 pass**, budget reconciliation **500/500**.
- Current `output.csv` SHA-256: `567924e7dc4e7fa74db7aa2ee86d1d6d013d3e26d5244404d616a31b3088fcf7`.

## 2. Implemented stages

### Stage 1: contracts, correctness, and provenance

- Added `orchestrate/contracts.py` for typed evidence claims, creative observations, experiment differences, prediction results, decision proposals/issues, validation results, evidence inventory, and execution context.
- Added `orchestrate/media.py` as the single parser for multi-line asset paths and video/image extensions.
- Corrected fee parsing, result-vs-start deadline classification, proposal/creative verbs, media-target selection, pending arm wording, held/varied overlap, mixed secondary-window handling, and shared-scope headroom double counting.
- Added execution context to `Plan.trace` with agents invoked, evidence inventory, claims, decision metadata, experiment differences, and critic issues.
- Added independent evaluator verification of comparison arm delivery IDs, spend, outcomes, primary/secondary values, arm labels, randomization status, and overconfident statistical wording.
- Added dataset, code, and training-frame fingerprints to the ML artifact metadata.

### Stage 2: structured experiment intelligence

`orchestrate/experiment.py` now reconstructs arm signatures from source ads, copy, CTA, media, eligible scope dimensions, and delivery dates. It reports:

- changed, held-fixed, and unknown dimensions;
- delivery/sample sizes;
- assignment-randomization status from assignment notes (`randomized`, `compromised`, `unknown`);
- primary cost/outcome difference with a deterministic 400-resample delivery bootstrap interval;
- secondary risk difference with a normal-approximation interval when denominators are valid;
- explicit limitations.

The implementation does not call an interval ?statistically significant? and does not attribute a multi-dimension result to one creative element.

### Stage 3: multimodal creative inspection

Added `orchestrate/media_inspection.py`:

- images: dimensions, format, and mode through Pillow when available;
- video: resolution, duration, frame rate, and sampled mean brightness through OpenCV when available;
- optional provider image description through the existing gateway;
- explicit limitations when the file, decoder, OCR, audio track, or semantic provider is unavailable.

Creative recommendations retain real segment evidence when present and now also cite measured image/video facts for assets without segment metrics. No audio, object, product, or offer claims are invented.

### Stage 4: ML validation and use policy

The historical delivery-outcome model was retrained with provenance metadata. Current validation results:

- selected model: `hist_gradient_boosting_poisson`;
- campaign-holdout MAE: **31.3766**, versus global/partial-pooling baseline **33.5444**;
- conformal 80% interval coverage: **0.9196**;
- secondary-limit classifier ROC AUC: **0.7756**, Brier **0.0567**, versus majority Brier **0.0633** and prior Brier **0.0593**.

The model remains **disabled for budget decisions**. Its main model uses post-delivery spend and engagement features, so it is an observed-performance estimator, not a pre-delivery incremental-response model. The response curve remains explicitly `causal_identified=false`. No model output changed an allocation.

### Stage 5: constrained allocation

Added `orchestrate/optimizer.py`. The scored problem is a continuous allocation with client budget, ad caps, and shared scope caps. Under the supported linear efficiency objective, descending-marginal-efficiency allocation is an exact continuous-knapsack solution. The solver returns binding constraints and an explicit `exact_continuous` status. The existing reservation strategy is unchanged. No discrete minimum spend, fixed charge, or invented response curve is introduced; therefore no artificial branch-and-bound tree is used for the scored data.

### Stage 6: critic and orchestration trace

Added a deterministic blocking critic in `orchestrate/critic.py`. It rejects:

- unreconciled budget arithmetic;
- allocations without confirmed/compliant evidence;
- aggregate scope-cap violations;
- missing decision-metric entries;
- uncited completed comparisons or creative sources;
- proposed tests without a decision rule.

The pipeline raises before emission if a critical issue is present. The final plan trace records the execution context, evidence inventory, claims, and critic result. Allocation remains the only numeric authority and is computed before narrative output.

### Stage 7: evaluation and reports

- Independent evaluator report: `code/evaluation/evaluation.md`, 500/500 pass.
- Quality report: `code/evaluation/quality_metrics.md`.
- ML validation report: `code/evaluation/ml_validation.md`.
- Usage/cost report: `code/evaluation/usage_report.md`; offline run used zero hosted calls and zero tokens.
- Gap analysis: `code/evaluation/upgrade_gap_analysis.md`.

## 3. Deliberately unsupported or constrained

The following are not claimed as complete:

- **No causal or marginal spend response is identified.** The data has no within-cell spend variation. Historical outcome models and response curves remain diagnostic only.
- **No hidden-label overfitting claim.** Hidden scored labels are unavailable; full-run metrics describe contract/evaluator validity, not gold accuracy.
- **No audio analysis.** No audio transcript source is supplied; audio observations are explicitly unavailable.
- **No semantic video understanding without a provider.** Offline inspection reports measured metadata and sampled frame brightness only.
- **No full LLM-driven intent parser in the scored run.** The deterministic intent parser remains the authoritative and tested path; model assistance is optional and disabled by default for reproducibility.
- **Claim records are internal trace metadata.** The published output schema is unchanged; `evidence_refs_json` remains record-level.
- **No artificial branch-and-bound.** The scored allocation is continuous; branch-and-bound would require discrete minimums or fixed charges not present in the contract.

## 4. Safety and contract checks

- Every emitted case has one plan row and one evaluator verdict.
- Allocations respect cutoff, campaign ad membership, advertisable scopes, aggregate scope caps, ad caps, and the client secondary limit.
- Allocations plus unallocated budget equal the request budget.
- Completed comparisons use recorded arm deliveries only.
- Proposed tests expose quoted cost, available unallocated budget, deadline kind, reporting-window requirement, and explicit unknown status when evidence is missing.
- Creative recommendations cite a source record and preserve the actual asset surface where possible.
- No post-cutoff record is used for labels or decisions.

## 5. Reproduction

```text
python -m pytest code/tests -q
python -m ruff check code
python -m orchestrate.ml.training --dataset-dir dataset --artifacts code/orchestrate/ml/artifacts --report code/evaluation/ml_validation.md
python code/main.py --no-llm --quality
```

## 6. Open engineering follow-ups

1. Add a provider-backed structured intent parser with schema validation and confidence, retaining regex as fallback.
2. Surface typed claim records in a schema-compatible evidence extension if the challenge permits extra fields.
3. Expand local media observations with OCR/scene detection only when a reproducible provider is available.
4. Add a discrete optimizer path if future requests introduce minimum spend increments or fixed charges.
5. Keep the ML model disconnected from allocation unless a genuinely pre-decision, validated, non-causal feature set is available.
