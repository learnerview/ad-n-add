"""Budget allocation strategies.

The allocator only ever funds candidates the evidence has already proven
eligible and within the secondary limit. It never spends more than the client
budget or a scope cap, and it deliberately leaves unsupported money unallocated.
"""
from __future__ import annotations

from dataclasses import dataclass

from .domain import Allocation, EvidenceBundle, Objective, Request
from .intent import Intent
from .optimizer import AllocationSolution, ConstrainedAllocationOptimizer


def _amt(value: float) -> float:
    return round(max(0.0, value), 2)


@dataclass
class GreedyAllocator:
    """Continuous optimizer used by the default policy.

    The historical name is retained for compatibility. Without agent
    priorities, descending efficiency is exact for continuous caps. With
    priorities, the solver honors that order and reports a priority-constrained
    solution rather than claiming global efficiency optimality.
    """

    optimizer: ConstrainedAllocationOptimizer = ConstrainedAllocationOptimizer()

    def solve(
        self,
        bundle: EvidenceBundle,
        intent: Intent,
        priorities: list[tuple[str, str]] | None = None,
        deferred: set[tuple[str, str]] | None = None,
    ) -> AllocationSolution:
        return self.optimizer.solve(bundle, intent, priorities, deferred)

    def allocate(
        self,
        bundle: EvidenceBundle,
        intent: Intent,
        priorities: list[tuple[str, str]] | None = None,
        deferred: set[tuple[str, str]] | None = None,
    ) -> tuple[list[Allocation], float]:
        solution = self.solve(bundle, intent, priorities, deferred)
        return solution.allocations, solution.unallocated_usd


@dataclass
class ReservationAllocator:
    """Pick at most one full-budget reservation with positive projected value."""

    def solve(
        self,
        bundle: EvidenceBundle,
        intent: Intent,
        priorities: list[tuple[str, str]] | None = None,
        deferred: set[tuple[str, str]] | None = None,
    ) -> AllocationSolution:
        request = bundle.request
        budget = float(request.budget_usd)
        deferred = deferred or set()
        options = [
            c for c in bundle.candidates
            if c.fundable
            and (c.ad_id, c.scope_id) not in deferred
            and (c.projected_net_usd or 0) > 0
        ]
        priority_index = {key: position for position, key in enumerate(priorities or [])}
        options.sort(
            key=lambda c: (
                priority_index.get((c.ad_id, c.scope_id), len(priority_index)),
                -(c.projected_net_usd or 0),
                c.spend_usd,
                c.ad_id,
                c.scope_id,
            )
        )
        for c in options:
            cap = c.cap_usd if c.cap_usd is not None else budget
            amount = _amt(min(budget, cap))
            if amount > 0:
                priority_constrained = (c.ad_id, c.scope_id) in priority_index
                return AllocationSolution(
                    allocations=[Allocation(c.ad_id, c.scope_id, amount)],
                    unallocated_usd=_amt(budget - amount),
                    objective_value=float(c.projected_net_usd or 0.0),
                    optimality_status=(
                        "priority_constrained_reservation"
                        if priority_constrained
                        else "single_reservation_heuristic"
                    ),
                )
        return AllocationSolution(
            allocations=[],
            unallocated_usd=_amt(budget),
            optimality_status="single_reservation_heuristic",
        )

    def allocate(
        self,
        bundle: EvidenceBundle,
        intent: Intent,
        priorities: list[tuple[str, str]] | None = None,
        deferred: set[tuple[str, str]] | None = None,
    ) -> tuple[list[Allocation], float]:
        solution = self.solve(bundle, intent, priorities, deferred)
        return solution.allocations, solution.unallocated_usd


@dataclass(frozen=True)
class DefaultAllocationPolicy:
    """Default strategy selection; replaceable without changing the pipeline."""

    def select(self, request: Request, intent: Intent) -> GreedyAllocator | ReservationAllocator:
        if request.objective == Objective.NET_VALUE and intent.reservation:
            return ReservationAllocator()
        return GreedyAllocator()
