"""Budget allocation strategies.

The allocator only ever funds candidates the evidence has already proven
eligible and within the secondary limit. It never spends more than the client
budget or a scope cap, and it deliberately leaves unsupported money unallocated.
"""
from __future__ import annotations

from dataclasses import dataclass

from .domain import Allocation, EvidenceBundle, Objective, Request
from .intent import Intent
from .optimizer import ConstrainedAllocationOptimizer


def _amt(value: float) -> float:
    return round(max(0.0, value), 2)


@dataclass
class GreedyAllocator:
    """Exact continuous optimizer used by the default policy.

    The historical name is retained for compatibility. The underlying solver
    proves optimality for the supplied continuous caps; it is not a
    first-fit heuristic even though the allocation order is greedy.
    """

    optimizer: ConstrainedAllocationOptimizer = ConstrainedAllocationOptimizer()

    def allocate(self, bundle: EvidenceBundle, intent: Intent) -> tuple[list[Allocation], float]:
        solution = self.optimizer.solve(bundle, intent)
        return solution.allocations, solution.unallocated_usd


@dataclass
class ReservationAllocator:
    """Pick at most one full-budget reservation with positive projected value."""

    def allocate(self, bundle: EvidenceBundle, intent: Intent) -> tuple[list[Allocation], float]:
        request = bundle.request
        budget = float(request.budget_usd)
        options = [c for c in bundle.candidates if c.fundable and (c.projected_net_usd or 0) > 0]
        options.sort(key=lambda c: (c.projected_net_usd or 0, -c.spend_usd), reverse=True)
        for c in options:
            cap = c.cap_usd if c.cap_usd is not None else budget
            amount = _amt(min(budget, cap))
            if amount > 0:
                return [Allocation(c.ad_id, c.scope_id, amount)], _amt(budget - amount)
        return [], _amt(budget)


@dataclass(frozen=True)
class DefaultAllocationPolicy:
    """Default strategy selection; replaceable without changing the pipeline."""

    def select(self, request: Request, intent: Intent) -> GreedyAllocator | ReservationAllocator:
        if request.objective == Objective.NET_VALUE and intent.reservation:
            return ReservationAllocator()
        return GreedyAllocator()
