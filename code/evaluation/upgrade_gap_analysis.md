# Upgrade and residual-risk analysis

**Updated:** 2026-12-13

## Previously identified gap addressed

The earlier implementation relied on deterministic request heuristics and a
fixed evidence-to-allocation sequence, with a model used primarily for creative
prose. It did not let an agent select additional evidence based on the
business question.

The current implementation adds a bounded evidence-investigation agent. It
chooses among read-only case tools, then proposes candidate priorities and
deferrals. The proposal is validated against the current request's fundable
candidate set; each priority and deferral must cite 1-5 report or limit source
IDs retrieved for that same placement. Accepted priority evidence is recorded
in the trace. Preferences affect optimizer ordering but cannot make
unsupported candidates eligible or set dollar amounts.

## Controls retained

- No arbitrary tools, code execution, network browsing, or direct campaign
  spend.
- At most three read-only tool calls before the final recommendation.
- Candidate IDs and tool arguments are checked against request-local data.
- Every priority/deferral source must match the candidate inspected in the
  current request; a mismatch causes explicit local fallback.
- The agent cannot set amounts or alter report values.
- A local allocator enforces caps, eligibility, budget, outcome confirmation,
  and secondary-metric limits.
- Invalid model output is explicitly traced and invokes the local evidence
  fallback.
- Grounding, critic, application validation, and independent evaluation remain
  in the pipeline.
- The trace records whether allocation followed the exact continuous
  historical-efficiency order, a model-priority-constrained order, or the
  reservation heuristic.

## Remaining gaps before a real-world rollout

1. Validate agent recommendations with domain experts on a representative
   historical decision set, not just the 37 worked examples.
2. Establish provider-specific data-retention approval, encrypted cache
   storage, and a documented deletion policy.
3. Add model-version/prompt pinning and regression thresholds to release
   automation.
4. Measure latency, token cost, failure rate, fallback rate, and business
   outcomes under a controlled rollout.
5. Add calibrated causal response evidence before claiming incremental value.
6. Establish human approval, role-based access, change logs, and rollback
   before integrating any media-buying execution API.

## Acceptance

The agentic path is tested with a mock model for tool use, changed candidate
priority, invalid candidate rejection, and explicit fallback. The full test and
scored run reports must be regenerated for the release being packaged. No
current report should be interpreted as evidence that the model improves
business outcomes.
