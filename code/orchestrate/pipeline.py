"""Agent orchestrator: one request to one evidence-grounded plan.

Execution order is fixed: parse intent -> build evidence -> allocate -> metrics
-> creative -> comparisons -> references -> rationale. Allocation cannot see the
narrative layer, and the narrative cannot change the numbers.

The pipeline depends on narrow ports only; the composition root selects the
concrete planners, readers, and allocator policy.
"""
from __future__ import annotations

from dataclasses import dataclass

from .contracts import AgentAdvice, EvidenceClaim, EvidenceInventory, ExecutionContext
from .critic import DecisionCritic
from .decision_audit import build_decision_audit
from .domain import Allocation, EvidenceBundle, Plan, Request
from .grounding import GroundingError, assert_grounded
from .ports import (
    AllocationPolicy,
    ComparisonBuilderPort,
    CreativeBuilderPort,
    DecisionAgentPort,
    EvidenceBuilderPort,
    EvidenceRefBuilderPort,
    IntentParserPort,
)
from .rationale import build_rationale


@dataclass(frozen=True)
class AgentPipeline:
    intent_parser: IntentParserPort
    evidence_builder: EvidenceBuilderPort
    allocation_policy: AllocationPolicy
    creative_builder: CreativeBuilderPort
    comparison_builder: ComparisonBuilderPort
    ref_builder: EvidenceRefBuilderPort
    decision_agent: DecisionAgentPort
    model_enabled: bool = False

    def run(self, request: Request) -> Plan:
        intent = self.intent_parser.parse(request)
        bundle = self.evidence_builder.build(request, intent)
        advice = self.decision_agent.advise(request, bundle, intent)

        allocator = self.allocation_policy.select(request, intent)
        allocation_solution = allocator.solve(
            bundle,
            intent,
            priorities=advice.priorities,
            deferred=advice.deferred_keys,
        )
        allocations = allocation_solution.allocations
        unallocated = allocation_solution.unallocated_usd

        creative = self.creative_builder.build(bundle, intent, allocations)
        comparisons = self.comparison_builder.build(bundle, intent, allocations, unallocated, creative)
        decision_metrics = self._decision_metrics(bundle, allocations, intent)
        evidence_refs = self.ref_builder.build(bundle, allocations, comparisons, creative)
        rationale = build_rationale(
            bundle, allocations, unallocated, comparisons, creative, agent_advice=advice
        )
        assert_grounded(bundle, allocations, comparisons, creative, evidence_refs, rationale)
        audit = build_decision_audit(bundle, allocations, unallocated, comparisons)
        critique = DecisionCritic(bundle).review(
            allocations,
            unallocated,
            decision_metrics,
            comparisons,
            creative,
            evidence_refs,
        )
        if critique.issues:
            raise GroundingError("critic blocked the plan: " + "; ".join(critique.issues[:5]))

        context = self._execution_context(
            request, intent, bundle, allocations, comparisons, creative, audit, advice
        )
        context.critic_issues = critique.details
        return Plan(
            case_id=request.case_id,
            allocations=allocations,
            unallocated_budget_usd=unallocated,
            decision_metrics=decision_metrics,
            creative_recommendations=creative,
            comparisons=comparisons,
            evidence_refs=evidence_refs,
            rationale=rationale,
            intent=intent.to_dict(),
            trace={
                "candidates": len(bundle.candidates),
                "eligible_scopes": [s.scope_id for s in bundle.eligible_scopes],
                "allocated": [(a.ad_variant_id, a.scope_id, a.allocation_usd) for a in allocations],
                "allocation_solution": allocation_solution.to_dict(),
                "model_enabled": self.model_enabled,
                "agentic_decision": advice.to_dict(),
                "audit": audit,
                "execution": context.to_dict(),
            },
        )

    def _execution_context(
        self, request, intent, bundle, allocations, comparisons, creative, audit, advice: AgentAdvice
    ):
        inventory = EvidenceInventory(
            case_id=request.case_id,
            as_of=request.as_of,
            eligible_scopes=[scope.scope_id for scope in bundle.eligible_scopes],
            campaign_ads=[ad.ad_id for ad in bundle.campaign_ads],
            peer_ads=[ad.ad_id for ad in bundle.peer_ads],
            candidates=len(bundle.candidates),
            comparison_ids=[
                comp["comparison_id"]
                for comp in comparisons
                if comp.get("status") == "analyzed" and comp.get("comparison_id")
            ],
            video_segment_delivery_ids=sorted(
                {
                    delivery_id
                    for candidate in bundle.candidates
                    for delivery_id in candidate.delivery_ids
                    if self._has_segments(delivery_id)
                }
            ),
            missing=list(bundle.notes),
        )
        claims: list[dict] = []
        index = bundle.candidate_index()
        for allocation in allocations:
            candidate = index.get((allocation.ad_variant_id, allocation.scope_id))
            if candidate is None:
                continue
            source_ids = list(dict.fromkeys(
                list(candidate.outcome_report_ids)
                + list(candidate.secondary_report_ids)
                + list(candidate.ad_limit_ids)
            ))
            claims.append(
                EvidenceClaim(
                    claim_id=f"allocation:{allocation.ad_variant_id}:{allocation.scope_id}",
                    claim_text=(
                        f"Fund {allocation.ad_variant_id} in {allocation.scope_id} for "
                        f"${allocation.allocation_usd:g}."
                    ),
                    source_ids=source_ids,
                    source_type="metric",
                    observed_value={
                        "qualifying_outcomes": candidate.outcomes,
                        "primary": candidate.primary.to_dict(),
                        "secondary": candidate.secondary.to_dict(),
                    },
                    relevant_dimensions={
                        "ad_variant_id": allocation.ad_variant_id,
                        "scope_id": allocation.scope_id,
                        "as_of": request.as_of,
                    },
                    as_of=request.as_of,
                    supporting_calculation=(
                        "Confirmed primary and secondary recomputed from cutoff-safe "
                        "delivery reports; amount is bounded by the client budget, ad cap, "
                        "and scope cap."
                    ),
                ).to_dict()
            )
        for comparison in comparisons:
            if comparison.get("status") == "analyzed" and comparison.get("comparison_id"):
                claims.append(
                    EvidenceClaim(
                        claim_id=f"comparison:{comparison['comparison_id']}",
                        claim_text=str(comparison.get("finding") or "Completed comparison."),
                        source_ids=[str(comparison["comparison_id"])],
                        source_type="experiment",
                        observed_value={
                            "arms": comparison.get("arm_results"),
                            "difference": comparison.get("experiment_difference"),
                        },
                        relevant_dimensions={"status": "analyzed"},
                        as_of=request.as_of,
                        supporting_calculation=(
                            "Arm spend, primary, and secondary values independently "
                            "recomputed from recorded deliveries; intervals are approximate."
                        ),
                    ).to_dict()
                )
        for rec in creative:
            source_id = rec.get("source_id")
            if not source_id:
                continue
            claims.append(
                EvidenceClaim(
                    claim_id=f"creative:{source_id}",
                    claim_text=str(rec.get("proposed_change") or "Creative recommendation."),
                    source_ids=[str(source_id)],
                    source_type="creative",
                    observed_value={"element": rec.get("element"), "reference": rec.get("reference")},
                    relevant_dimensions={"ad_variant_id": rec.get("ad_variant_id")},
                    as_of=request.as_of,
                    supporting_calculation="Recommendation is tied to the cited asset or segment record.",
                ).to_dict()
            )
        context = ExecutionContext(
            case_id=request.case_id,
            request={
                "campaign_id": request.campaign_id,
                "as_of": request.as_of,
                "decision_deadline": request.decision_deadline,
                "budget_usd": request.budget_usd,
                "objective": request.objective.value,
                "success_event": request.success_event,
            },
            intent=intent.to_dict(),
            evidence=inventory.to_dict(),
            claims=claims,
            decision={
                "allocations": [
                    {
                        "ad_variant_id": a.ad_variant_id,
                        "scope_id": a.scope_id,
                        "allocation_usd": a.allocation_usd,
                    }
                    for a in allocations
                ],
                "audit": audit,
            },
            experiment_differences=[
                comp.get("experiment_difference")
                for comp in comparisons
                if comp.get("status") == "analyzed" and comp.get("experiment_difference")
            ],
            critic_issues=list((audit or {}).get("findings") or []),
            iterations=1,
        )
        context.invoke("intent_parser", "Normalize the client request and extract constraints.")
        context.invoke("evidence_builder", "Build cutoff-safe candidates from source records.")
        context.invoke("allocator", "Allocate only confirmed, compliant candidates.", allocated=len(allocations))
        context.invoke(
            "decision_agent",
            "Investigate with bounded read-only tools and prioritize or defer eligible candidates.",
            mode=advice.mode,
            model_calls=advice.model_calls,
            tools_used=[tool["tool"] for tool in advice.tools_used],
            deferred=len(advice.deferred),
        )
        context.invoke("creative_builder", "Ground creative recommendations in linked assets.", recommendations=len(creative))
        context.invoke("comparison_builder", "Reconstruct completed tests and design proposed tests.", comparisons=len(comparisons))
        return context

    def _has_segments(self, delivery_id: str) -> bool:
        store = getattr(self.evidence_builder, "store", None)
        if store is None:
            return False
        try:
            return bool(store.segments_for(delivery_id))
        except Exception:
            return False

    # --------------------------------------------------------------- metrics
    def _decision_metrics(self, bundle: EvidenceBundle, allocations: list[Allocation], intent) -> list[dict]:
        index = bundle.candidate_index()
        seen: set[tuple[str, str]] = set()
        ordered = []
        for alloc in allocations:
            key = (alloc.ad_variant_id, alloc.scope_id)
            if key in index and key not in seen:
                ordered.append(index[key])
                seen.add(key)
        rest = [c for c in bundle.candidates if (c.ad_id, c.scope_id) not in seen]
        rest.sort(key=lambda c: (0 if c.fundable else 1, -c.efficiency, c.ad_id, c.scope_id))
        ordered.extend(rest)

        out: list[dict] = []
        for c in ordered:
            entry = {
                "ad_variant_id": c.ad_id,
                "scope": {"scope_id": c.scope_id},
                "spend_usd": round(c.spend_usd, 2),
                "qualifying_outcomes": c.outcomes,
                "primary": c.primary.to_dict(),
                "secondary": c.secondary.to_dict(),
            }
            if intent.reservation:
                entry["projected_outcomes"] = c.projected_outcomes
                entry["projected_net_value_usd"] = round(c.projected_net_usd, 2) if c.projected_net_usd is not None else None
            out.append(entry)
        return out
