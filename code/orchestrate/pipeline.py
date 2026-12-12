"""Agent orchestrator: one request to one evidence-grounded plan.

Execution order is fixed: parse intent -> build evidence -> allocate -> metrics
-> creative -> comparisons -> references -> rationale. Allocation cannot see the
narrative layer, and the narrative cannot change the numbers.
"""
from __future__ import annotations

from dataclasses import dataclass

from .allocator import select_allocator
from .comparisons import ComparisonBuilder
from .creative import CreativeBuilder
from .domain import Allocation, EvidenceBundle, Plan, Request
from .evidence import EvidenceBuilder
from .intent import IntentParser
from .metrics import MetricEngine
from .rationale import build_rationale
from .refs import EvidenceRefBuilder
from .repositories import DataStore


@dataclass
class AgentPipeline:
    store: DataStore
    llm: object | None = None

    def __post_init__(self) -> None:
        self.metrics = MetricEngine(self.store)
        self.intent_parser = IntentParser()
        self.evidence_builder = EvidenceBuilder(self.store, self.metrics)
        self.creative_builder = CreativeBuilder(self.store, self.llm)
        self.comparison_builder = ComparisonBuilder(self.store, self.metrics)
        self.ref_builder = EvidenceRefBuilder(self.store)

    def run(self, request: Request) -> Plan:
        intent = self.intent_parser.parse(request)
        bundle = self.evidence_builder.build(request, intent)

        allocator = select_allocator(request, intent)
        allocations, unallocated = allocator.allocate(bundle, intent)

        creative = self.creative_builder.build(bundle, intent, allocations)
        comparisons = self.comparison_builder.build(bundle, intent, allocations, unallocated, creative)
        decision_metrics = self._decision_metrics(bundle, allocations, intent)
        evidence_refs = self.ref_builder.build(bundle, allocations, comparisons, creative)
        rationale = build_rationale(bundle, allocations, unallocated, comparisons, creative)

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
                "model_enabled": bool(getattr(self.llm, "enabled", False)),
            },
        )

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
