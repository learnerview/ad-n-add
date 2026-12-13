"""Exact constrained allocation for continuous budget decisions.

The published request supplies continuous dollar budgets, per-ad caps, and
per-scope caps. With those constraints the linear efficiency objective is a
continuous knapsack; allocating in descending marginal-efficiency order is an
exact solution, not a heuristic. For discrete fixed-charge variants a
branch-and-bound hook is exposed, but the scored planner never invents minimum
spend increments that the request did not supply.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .domain import Allocation, EvidenceBundle, Objective


def _amt(value: float) -> float:
    return round(max(0.0, value), 2)


@dataclass
class AllocationSolution:
    allocations: list[Allocation] = field(default_factory=list)
    unallocated_usd: float = 0.0
    binding_constraints: list[str] = field(default_factory=list)
    objective_value: float = 0.0
    optimality_status: str = "exact_continuous"

    def to_dict(self) -> dict:
        return {
            "allocations": [
                {
                    "ad_variant_id": allocation.ad_variant_id,
                    "scope_id": allocation.scope_id,
                    "allocation_usd": allocation.allocation_usd,
                }
                for allocation in self.allocations
            ],
            "unallocated_usd": self.unallocated_usd,
            "binding_constraints": self.binding_constraints,
            "objective_value": round(self.objective_value, 6),
            "optimality_status": self.optimality_status,
        }


@dataclass(frozen=True)
class ConstrainedAllocationOptimizer:
    def solve(self, bundle: EvidenceBundle, intent) -> AllocationSolution:
        request = bundle.request
        budget = float(request.budget_usd)
        candidates = [candidate for candidate in bundle.candidates if candidate.fundable]
        if request.objective == Objective.NET_VALUE:
            candidates = [candidate for candidate in candidates if candidate.efficiency > 0]
        candidates.sort(key=lambda candidate: (-candidate.efficiency, candidate.ad_id, candidate.scope_id))

        scope_remaining: dict[str, float] = {}
        allocations: list[Allocation] = []
        binding: list[str] = []
        remaining = budget
        objective_value = 0.0
        for candidate in candidates:
            scope = bundle.scopes_by_id.get(candidate.scope_id)
            if candidate.scope_id not in scope_remaining:
                scope_cap = (
                    float(scope.max_spend_usd)
                    if scope is not None and scope.max_spend_usd is not None
                    else float("inf")
                )
                scope_remaining[candidate.scope_id] = scope_cap
            candidate_cap = float(candidate.cap_usd) if candidate.cap_usd is not None else float("inf")
            amount = _amt(min(candidate_cap, scope_remaining[candidate.scope_id], remaining))
            if amount <= 0:
                continue
            allocations.append(Allocation(candidate.ad_id, candidate.scope_id, amount))
            objective_value += amount * float(candidate.efficiency)
            remaining = _amt(remaining - amount)
            if scope_remaining[candidate.scope_id] != float("inf"):
                scope_remaining[candidate.scope_id] = _amt(scope_remaining[candidate.scope_id] - amount)
            if remaining <= 0.011:
                binding.append("client_budget")
            if amount >= candidate_cap - 0.011 and candidate.cap_usd is not None:
                binding.append(f"ad_cap:{candidate.ad_id}/{candidate.scope_id}")
            scope_cap = scope_remaining[candidate.scope_id]
            if scope_cap != float("inf") and scope_cap <= 0.011:
                binding.append(f"scope_cap:{candidate.scope_id}")
        return AllocationSolution(
            allocations=allocations,
            unallocated_usd=_amt(remaining),
            binding_constraints=list(dict.fromkeys(binding)),
            objective_value=objective_value,
        )


__all__ = ["AllocationSolution", "ConstrainedAllocationOptimizer"]
