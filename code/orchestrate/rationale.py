"""Rationale writer: short, factual, and aligned to the client's constraints."""
from __future__ import annotations

from .contracts import AgentAdvice
from .domain import Allocation, EvidenceBundle, Objective, Status


def build_rationale(
    bundle: EvidenceBundle,
    allocations: list[Allocation],
    unallocated: float,
    comparisons: list[dict],
    creative: list[dict],
    agent_advice: AgentAdvice | None = None,
) -> str:
    request = bundle.request
    index = bundle.candidate_index()
    sentences: list[str] = []

    goal = {
        Objective.COST_PER_OUTCOME: "the lowest cost per qualifying outcome",
        Objective.MAX_CONFIRMED_OUTCOMES: "the most confirmed qualifying outcomes",
        Objective.NET_VALUE: "the highest net contribution",
    }.get(request.objective, request.objective.value)
    sentences.append(
        f"Goal: {goal} while keeping {request.secondary_metric} "
        f"{request.secondary_operator} {request.secondary_limit_pct:g}% under a ${request.budget_usd:g} budget "
        f"(evidence cutoff {request.as_of})."
    )

    deferred = agent_advice.deferred_keys if agent_advice and agent_advice.mode == "agentic" else set()
    if allocations:
        pieces = []
        for alloc in allocations:
            cand = index.get((alloc.ad_variant_id, alloc.scope_id))
            region = bundle.scopes_by_id[alloc.scope_id].region if alloc.scope_id in bundle.scopes_by_id else alloc.scope_id
            if cand is None:
                pieces.append(f"{alloc.ad_variant_id} in {region} at ${alloc.allocation_usd:g}")
                continue
            primary = cand.primary
            secondary = cand.secondary
            desc = f"{alloc.ad_variant_id} in {region} at ${alloc.allocation_usd:g}"
            if primary.value is not None:
                if primary.name == "cost_per_outcome":
                    desc += f" (${primary.value:.2f} per outcome"
                elif primary.name == "net_value":
                    desc += f" (observed net ${primary.value:.2f}"
                else:
                    desc += f" ({int(primary.value)} outcomes"
                if secondary.value is not None:
                    desc += f"; {secondary.value:.2f}% vs the {request.secondary_limit_pct:g}% limit)"
                else:
                    desc += ")"
            pieces.append(desc)
        sentences.append("Fund " + "; ".join(pieces) + ".")
    else:
        if deferred:
            sentences.append(
                f"The agent deferred {len(deferred)} otherwise-fundable placement(s) after "
                f"request-specific evidence review, so the ${unallocated:g} budget is held "
                "for human review."
            )
        else:
            sentences.append(_no_allocation_reason(bundle, unallocated))

    if unallocated > 0 and allocations:
        if deferred:
            sentences.append(
                f"The agent deferred {len(deferred)} otherwise-fundable placement(s); "
                f"${unallocated:g} remains unallocated pending human review."
            )
        else:
            sentences.append(_remaining_unallocated_reason(bundle, allocations, unallocated))

    rejected = _rejected_sentence(bundle, allocations, deferred)
    if rejected:
        sentences.append(rejected)

    analyzed = [c for c in comparisons if c.get("status") == "analyzed"]
    proposed = [c for c in comparisons if c.get("status") == "proposed"]
    if analyzed:
        sentences.append(f"Completed comparison {analyzed[0].get('comparison_id')} is reflected in the ranking.")
    if proposed:
        sentences.append("A follow-up test is proposed to resolve the remaining creative uncertainty.")
    if creative:
        sentences.append(f"Creative next step: {creative[0].get('proposed_change', '')}")

    pending = [
        c for c in bundle.candidates
        if c.primary.status == Status.PENDING or c.secondary.status == Status.PENDING
    ]
    if pending and not allocations:
        sentences.append("Pending reports were excluded because they settle after the cutoff.")
    return " ".join(sentences)


def _no_allocation_reason(bundle: EvidenceBundle, unallocated: float) -> str:
    request = bundle.request
    if request.budget_usd <= 0:
        return "The request budget is $0, so no allocation is possible."
    if not bundle.candidates:
        return (
            "No campaign-ad delivery was available at the cutoff, so no allocation "
            "could be supported."
        )
    if all(
        candidate.cap_usd is not None and candidate.cap_usd <= 0
        for candidate in bundle.candidates
    ):
        return (
            "Every candidate had zero approved spend headroom at the cutoff, so the "
            f"${unallocated:g} budget is left unallocated."
        )
    if not any(candidate.primary.status == Status.CONFIRMED for candidate in bundle.candidates):
        return (
            "No candidate had a confirmed primary outcome by the cutoff, so the "
            f"${unallocated:g} budget is left unallocated."
        )
    if all(
        candidate.secondary.status == Status.CONFIRMED
        and candidate.secondary.meets_limit is False
        for candidate in bundle.candidates
    ):
        return (
            f"Every confirmed candidate breached the {request.secondary_metric} limit, "
            f"so the ${unallocated:g} budget is left unallocated."
        )
    if not any(candidate.outcomes for candidate in bundle.candidates):
        return (
            "No candidate recorded a qualifying outcome at the cutoff, so the "
            f"${unallocated:g} budget is left unallocated."
        )
    return (
        "No candidate had settled, limit-compliant evidence with remaining spend "
        f"headroom, so the ${unallocated:g} budget is left unallocated."
    )


def _remaining_unallocated_reason(
    bundle: EvidenceBundle, allocations: list[Allocation], unallocated: float
) -> str:
    fundable = [candidate for candidate in bundle.candidates if candidate.fundable]
    if not fundable:
        return (
            f"The remaining ${unallocated:g} is unallocated because no other "
            "candidate had settled, limit-compliant evidence."
        )
    if bundle.request.objective == Objective.NET_VALUE and all(
        candidate.efficiency <= 0 for candidate in fundable
    ):
        return (
            f"The remaining ${unallocated:g} is unallocated because no candidate "
            "had positive projected net contribution."
        )
    allocated = {(a.ad_variant_id, a.scope_id): a.allocation_usd for a in allocations}
    scope_used: dict[str, float] = {}
    for allocation in allocations:
        scope_used[allocation.scope_id] = (
            scope_used.get(allocation.scope_id, 0.0) + allocation.allocation_usd
        )
    by_scope: dict[str, list] = {}
    for candidate in fundable:
        by_scope.setdefault(candidate.scope_id, []).append(candidate)
    headroom = 0.0
    for scope_id, candidates in by_scope.items():
        candidate_room = 0.0
        for candidate in candidates:
            cap = candidate.cap_usd
            used = allocated.get((candidate.ad_id, candidate.scope_id), 0.0)
            candidate_room += (
                float("inf") if cap is None else max(0.0, cap - used)
            )
        scope = bundle.scopes_by_id.get(scope_id)
        scope_room = (
            float("inf")
            if scope is None or scope.max_spend_usd is None
            else max(0.0, scope.max_spend_usd - scope_used.get(scope_id, 0.0))
        )
        headroom += min(candidate_room, scope_room)
    if headroom <= unallocated + 0.011:
        return (
            f"The remaining ${unallocated:g} is unallocated because approved scope "
            "and ad-level caps are exhausted; we do not extrapolate beyond observed "
            "delivery."
        )
    return (
        f"The remaining ${unallocated:g} is unallocated because no further "
        "candidate had settled, limit-compliant evidence."
    )


def _rejected_sentence(
    bundle: EvidenceBundle,
    allocations: list[Allocation],
    deferred: set[tuple[str, str]] | None = None,
) -> str:
    """Explain the closest rejected placements so citations and prose agree."""
    allocated = {(a.ad_variant_id, a.scope_id) for a in allocations}
    deferred = deferred or set()
    rejected = []
    for cand in bundle.candidates:
        if (cand.ad_id, cand.scope_id) in allocated:
            continue
        if (cand.ad_id, cand.scope_id) in deferred:
            continue
        if cand.primary.status != Status.CONFIRMED:
            continue
        if cand.secondary.status == Status.CONFIRMED and cand.secondary.meets_limit is False:
            reason = (
                f"{cand.secondary.name} {cand.secondary.value:.2f}% misses the "
                f"{bundle.request.secondary_limit_pct:g}% limit"
            )
        elif cand.secondary.status in (Status.PENDING, Status.PARTIAL_WINDOW):
            reason = f"its {cand.secondary.name} report is {cand.secondary.status.value}"
        elif cand.fundable:
            reason = "the approved cap or remaining budget was exhausted"
        else:
            continue
        scope = bundle.scopes_by_id.get(cand.scope_id)
        region = scope.region if scope else cand.scope_id
        rejected.append((cand.efficiency, f"{cand.ad_id} in {region} ({reason})"))
    if not rejected:
        return ""
    rejected.sort(key=lambda item: (-item[0], item[1]))
    return "Closest rejected alternatives: " + "; ".join(item[1] for item in rejected[:2]) + "."
