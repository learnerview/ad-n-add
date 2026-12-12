# Research notes and interview guide

## Research scope

The review focused on five questions:

1. What separates a credible marketing decision from a dashboard ranking?
2. When should an agent use experiments versus observational measurement?
3. What does a production agent need beyond a prompt and a tool loop?
4. Which security, privacy, and governance controls are expected in 2026?
5. Which advanced methods are justified by this dataset, and which are not?

## Sources reviewed

- London Research Centre for Marketing AI, causal inference and marketing
  incrementality:
  <https://londonresearchcentreformarketingai.org.uk/research/009-causal-inference-marketing-incrementality>
- Springer, open-source marketing-mix modeling and decision support (2026):
  <https://link.springer.com/article/10.1007/s40547-026-00161-4>
- Microsoft Cloud Adoption Framework, operational standards for AI agents:
  <https://learn.microsoft.com/en-us/azure/cloud-adoption-framework/ai-agents/operational-standards>
- Berkeley CLTC, Agentic AI Risk Management Standards Profile:
  <https://cltc.berkeley.edu/publication/agentic-ai-risk-profile>
- OWASP Top 10 for Agentic Applications 2026:
  <https://genai.owasp.org/top-10-for-agentic-applications-2026>
- OpenTelemetry GenAI semantic conventions:
  <https://github.com/open-telemetry/semantic-conventions-genai/releases>
- Decentriq, privacy-safe measurement and clean rooms:
  <https://www.decentriq.com/article/clean-rooms-privacy-safe-media-measurement>

## What the research changed

### Adopted

- **Cutoff discipline and provenance.** Every claim must trace to records
  available by `as_of`, with a source ID.
- **Experiment-aware comparisons.** Completed comparisons are reconstructed from
  their arms; a changed element gets credit only when the design isolates it.
- **Explicit decision rules.** Proposed tests state what changes, what stays
  fixed, and what result would switch the plan.
- **Conservative action.** Unsupported or unsettled spend remains unallocated.
- **Independent evaluation.** The evaluator recomputes from source records
  instead of trusting the plan.
- **Audit metadata.** Evidence grades, secondary-rate intervals, support counts,
  and risk flags make uncertainty visible without changing the approved spend.
- **Operational guardrails.** Readiness fingerprint, structured logs, request
  correlation, read-only container, non-root user, optional bearer auth, and
  deterministic fallback.
- **Security and privacy by default.** No hosted calls without a key; no secrets
  in logs or archives; model output cannot alter numeric decisions.

### Evaluated but not used in the scored path

- **Multi-agent orchestration.** The task is a bounded single-request pipeline.
  A planner/executor/critic swarm would add latency, cost, and failure modes
  without improving the numeric contract.
- **Autonomous tool loop.** The evidence sources are a fixed local release pack.
  Unrestricted tool selection would increase risk and reduce reproducibility.
- **Media-mix modeling.** The release pack is a short, campaign-level delivery
  snapshot with sparse channels and no long enough time series for a credible
  MMM. A fitted MMM here would be a false precision claim.
- **Synthetic training labels.** They would not validate hidden-set behavior and
  could contaminate the only supplied ground truth. The solution therefore keeps
  the 37 worked sample plans as the only supervised evaluation set.
- **Bayesian response curves in the allocator.** The data does not support stable
  per-placement saturation curves. The audit reports descriptive intervals
  instead of pretending to have posterior decision guarantees.
- **Global portfolio optimization.** Cross-channel cannibalization and
  elasticity are not identified in this dataset. Greedy constrained selection is
  the honest choice.

### Roadmap if real data were available

1. Randomized geo holdouts or switchbacks for incrementality.
2. Pre-registered power calculations and decision rules.
3. Hierarchical Bayesian response curves with credible intervals.
4. Calibration between experiments, MMM, and always-on attribution.
5. Constrained portfolio optimization under uncertainty.
6. Privacy-safe clean-room measurement for partner data.
7. Continuous drift monitoring and periodic re-evaluation.

## Why the solution is a real decision system

The problem is not "classify an ad". It is a constrained decision under
uncertainty:

- the client has a fixed budget;
- the primary goal and a protected secondary metric can conflict;
- evidence arrives late and unevenly;
- spend caps are per scope and per ad;
- creative changes need a test design, not just a suggestion.

This implementation handles those constraints explicitly. It does not hide them
inside a model score.

## Ten-minute walkthrough

1. **Frame the decision.** One request, one budget, one primary metric, one
   secondary limit, one cutoff.
2. **Show the evidence path.** Eligible scopes, campaign ads, deliveries before
   `as_of`, latest settled outcome and secondary snapshots, effective cap.
3. **Show the allocation rule.** Fund confirmed and compliant placements by
   observed efficiency up to cap and budget; leave the rest unallocated.
4. **Show the explanation.** Completed comparison, proposed test, creative
   recommendation, evidence references, rationale.
5. **Show the independent check.** The evaluator recomputes the same facts and
   validates budget, caps, statuses, and limit flags.
6. **Show the quality evidence.** 37/37 exact sample allocations; 100% funded
   placement F1; 500/500 evaluator pass; 500/500 budget reconciliation.
7. **Show the operational story.** CLI, API, Docker, readiness fingerprint,
   structured logs, optional auth, deterministic model fallback.
8. **State the limits.** Observational association is not causal lift; there is
   no MMM; the optimizer is a constrained heuristic; hidden gold labels are not
   available.

## Likely interview questions

**Why not use an LLM for allocation?**
Because the contract is numeric and auditable. A model can describe an image or
rewrite validated creative prose, but it cannot reliably recompute caps, settled
metrics, and budget arithmetic. The submitted run used Groq for creative prose;
the allocation and scored labels remain deterministic.

**Why greedy allocation?**
It is transparent and respects the actual constraints. The data does not identify
saturation curves or cross-channel cannibalization, so a more complex optimizer
would add unsupported assumptions. The extension point is clean if better data
arrives.

**How do you avoid look-ahead bias?**
Every delivery, outcome, secondary, limit, segment, and comparison row is filtered
by its report date against `as_of`. A result that settles later is not confirmed.

**How do you handle a pending result?**
It is excluded from funding. It can still appear in decision metrics with a
pending or partial-window status so the reviewer sees why it was not funded.

**What is the biggest causal limitation?**
Observed cost per outcome is associational. Targeting, seasonality, auction
selection, and reporting differences can confound it. The system says this
explicitly and uses completed comparisons when available.

**How do you know the agent is correct?**
Three layers: plan validation, an independent evaluator that recomputes from raw
records, and supervised quality metrics on the 37 worked samples. Full-run
compliance is reported separately because hidden gold labels are unavailable.

**What happens if the model provider fails?**
The deterministic path still produces the plan. Provider errors fall back; they
do not fail the request or change allocation.

**How do you handle a bad batch row?**
Each row is isolated. A failure produces a fallback plan that leaves the full
budget unallocated, and the rest of the batch continues. `--fail-fast` is
available for development.

**How is the service secured?**
Optional bearer auth on case and plan routes, non-root read-only container,
read-only dataset, no secrets in logs, no hosted calls by default, and a model
boundary that cannot change numbers.

**What would you build next?**
Randomized incrementality tests, hierarchical Bayesian response curves, MMM
calibration, portfolio optimization under uncertainty, and privacy-safe
measurement. Each requires data this challenge does not provide.

## Short answer for "is this production quality?"

It is production-minded for the scope of the challenge: deterministic, tested,
containerized, observable, evaluable, and explicit about its limits. It is not a
claim that observational data proves incrementality, and it does not pretend to
be a full MMM or autonomous media buyer.
