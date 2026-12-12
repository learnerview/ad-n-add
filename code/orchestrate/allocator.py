"""Budget allocation strategies.

The allocator only ever funds candidates the evidence has already proven
eligible and within the secondary limit. It never spends more than the client
budget or a scope cap, and it deliberately leaves unsupported money unallocated.
"""
from __future__ import annotations

from dataclasses import dataclass

from .domain import Allocation, EvidenceBundle, Objective, Request
from .intent import Intent


def _amt(value: float) -> float:
    return round(max(0.0, value), 2)


@dataclass
class GreedyAllocator:
    """Fill the most efficient eligible placements first, respecting caps."""

    def allocate(self, bundle: EvidenceBundle, intent: Intent) -> tuple[list[Allocation], float]:
        request = bundle.request
        budget = float(request.budget_usd)
        candidates = [c for c in bundle.candidates if c.fundable]
        if request.objective == Objective.NET_VALUE:
            candidates = [c for c in candidates if c.efficiency > 0]
        candidates.sort(key=lambda c: (-c.efficiency, c.ad_id, c.scope_id))

        scope_remaining: dict[str, float] = {}
        allocated: list[Allocation] = []
        remaining = budget
        for c in candidates:
            scope = bundle.scopes_by_id.get(c.scope_id)
            if c.scope_id not in scope_remaining:
                cap = scope.max_spend_usd if scope and scope.max_spend_usd is not None else float("inf")
                scope_remaining[c.scope_id] = cap
            cap = c.cap_usd if c.cap_usd is not None else float("inf")
            amount = _amt(min(cap, scope_remaining[c.scope_id], remaining))
            if amount <= 0:
                continue
            allocated.append(Allocation(c.ad_id, c.scope_id, amount))
            remaining = _amt(remaining - amount)
            scope_remaining[c.scope_id] = _amt(scope_remaining[c.scope_id] - amount) \
                if scope_remaining[c.scope_id] != float("inf") else float("inf")
        return allocated, _amt(remaining)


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
