# Runtime architecture

## Design goal

Use an adaptive, model-driven agent to investigate each request and choose
which evidence should influence the recommendation, while keeping numeric
execution and external effects bounded. The agent can inspect data and make a
proposal; it cannot spend money, execute code, or bypass verification.

## Components and request flow

```text
CLI / FastAPI
      |
PlanningService -- validates request and response
      |
AgentPipeline
  1. IntentParser                extracts explicit constraints and task hints
  2. EvidenceBuilder             builds the cutoff-safe case evidence
  3. AgenticDecisionAgent        selects read-only investigations; ranks/defers candidates
  4. AllocationPolicy/Optimizer  turns eligible priorities into constrained amounts
  5. Creative/Comparison/Refs    builds evidence-backed response content
  6. Grounding + DecisionCritic  blocks unsupported or inconsistent plans
      |
Evaluator -- independently recomputes the scored run
```

The agent's allowed tools are `get_campaign_brief`, `inspect_candidate`,
`inspect_comparison`, and `inspect_creative`. A run is bounded to at most three
tool calls plus a final model response. OpenAI-compatible providers use native
tool/function calling; other gateways use a strict JSON action protocol. Tool
arguments are schema-checked, responses are size-limited, and all tools read
only the request's local evidence. The model never receives a generic SQL,
shell, browser, or write tool.

## Agent-to-optimizer contract

The decision agent returns only:

- an ordered list of known, fundable `(ad_id, scope_id)` candidates;
- optional deferrals, each naming a known fundable pair and a brief reason;
- a short decision summary for the trace.

Every priority and deferral must cite 1-5 report or limit IDs retrieved by
`inspect_candidate` for that same placement. The priority evidence is recorded
in the trace. Uninspected, uncited, or cross-candidate decisions are rejected.
The optimizer chooses all allocation amounts. It uses agent priorities before
historical efficiency, then respects per-placement and shared-scope caps and
the client budget. A deferral removes that candidate from the current plan; if
the remaining supported inventory cannot absorb the budget, the difference
stays unallocated. Reservation-style net-value planning also keeps its
positive-value constraint.

With no model priorities, descending historical efficiency is exact for the
planner's continuous linear allocation objective. When a model priority is
used, that preference deliberately takes precedence over efficiency; the
trace marks the solution `priority_constrained`. Neither status proves
causal lift or a future return.

## Responsibility and dependency boundaries

| Principle | Implementation boundary |
| --- | --- |
| Single responsibility | Evidence construction, metric reconstruction, allocation, comparison analysis, grounding, delivery, and evaluation live in separate modules. |
| Open/closed | Allocation strategies and model gateways are selected behind policy/port interfaces, so providers and policies can be replaced without rewriting metric rules. |
| Liskov substitution | Runtime adapters satisfy the declared ports and can be replaced with test fakes without changing the use-case contract. |
| Interface segregation | Small ports such as `ModelGateway` and `AllocationPolicy` isolate separate collaborators. `EvidenceCatalog` remains a broader read interface for the pipeline and evaluator. |
| Dependency inversion | The pipeline depends on port protocols; the composition root supplies filesystem, model, and API/CLI adapters. |

This is a practical design mapping, not a formal SOLID certification.

Candidate priorities are not forecasts or causal lift estimates. The agent
cannot turn an unconfirmed outcome or secondary metric into a fundable
candidate. A deterministic critic and application validation independently
check the result before it reaches CSV or HTTP output.

## Model and fallback behavior

When a provider is configured and enabled, the model participates in
request-specific investigation and allocation prioritization. Optional creative
description or prose enhancement may use the same gateway. Provider output is
untrusted and validated.

When no provider is enabled, or when the agent returns malformed output,
selects unknown candidates, or encounters a provider failure, the planner
records an explicit `local_evidence_fallback` status and uses the local
evidence policy. Exceptions in the remaining planning pipeline are surfaced by
the service; batch requests isolate individual failures and return a
conservative no-allocation row only when fallback rows are enabled.

The local fallback is useful for offline operation, challenge reproduction,
and recovery. It is not presented as an adaptive agent.

## Data boundaries and evidence

`DataStore` loads the release pack as a read-only snapshot. `EvidenceBuilder`
limits delivery and report records to `as_of`, resolves eligible scopes and
approved limits, and attaches report IDs. Tools use the same request-scoped
candidate inventory; there is no cross-case lookup.

The execution trace records:

- planner mode and fallback reason;
- model-call count and tool names (not prompt contents);
- candidate priorities and deferrals;
- evidence inventory, claims, comparisons, and critic findings.

The full scored run writes one JSONL record per case to
`evaluation/agent_traces.jsonl`. It records tool arguments and source IDs, not
raw prompts or provider credentials. Keep this generated file out of source
control and include it in the packaged challenge solution.

Provider caches contain prompts/responses and must be treated as sensitive
local data. Production deployments should set a protected cache location or
disable persistence if policy requires it.

## Runtime interfaces

- `orchestrate/application/service.py`: transport-independent plan and batch
  use cases.
- `orchestrate/pipeline.py`: typed-port orchestration.
- `orchestrate/agentic.py`: bounded tool loop and response validation.
- `orchestrate/optimizer.py` and `allocator.py`: amount calculation and
  constraint enforcement.
- `orchestrate/critic.py` and `application/validation.py`: pre-emission
  invariants.
- `orchestrate/evaluator.py`: independent scored-run validation.
- `orchestrate/interfaces/api.py` and `interfaces/cli.py`: delivery adapters.
- `orchestrate/infrastructure/container.py`: composition root.

See [decision methodology](decision_methodology.md) for what the data can
support, the [decision reference](decision_reference.md) for formulas and
numeric limits, [reproduction and evaluation](reproduction_and_evaluation.md)
for run claims, and [production governance](production_governance.md) for the
controls required around hosted inference and client budget recommendations.
