"""Rationale writer: short, factual, and aligned to the client's constraints."""
from __future__ import annotations

from .domain import Allocation, EvidenceBundle, Objective, Status


def build_rationale(
    bundle: EvidenceBundle,
    allocations: list[Allocation],
    unallocated: float,
    comparisons: list[dict],
    creative: list[dict],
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
        sentences.append(
            f"No eligible placement had confirmed evidence that met the {request.secondary_metric} "
            f"limit at the cutoff, so the full ${request.budget_usd:g} stays unallocated."
        )

    if unallocated > 0:
        capped = _cap_bound(bundle, allocations)
        if capped:
            sentences.append(
                f"The remaining ${unallocated:g} is left unallocated because the approved and ad-level "
                f"spend caps are reached; we do not extrapolate beyond observed delivery."
            )
        else:
            sentences.append(
                f"The remaining ${unallocated:g} is left unallocated because no further candidate had "
                f"settled, limit-compliant evidence."
            )

    rejected = _rejected_sentence(bundle, allocations)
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


def _cap_bound(bundle: EvidenceBundle, allocations: list[Allocation]) -> bool:
    """True when funding is limited by approved caps rather than missing evidence."""
    eligible = {s.scope_id: s for s in bundle.eligible_scopes}
    total_cap = 0.0
    for scope in eligible.values():
        cap = scope.max_spend_usd
        if cap is None:
            return False
        total_cap += cap
    return total_cap <= bundle.request.budget_usd + 1e-9


def _rejected_sentence(bundle: EvidenceBundle, allocations: list[Allocation]) -> str:
    """Explain the closest rejected placements so citations and prose agree."""
    allocated = {(a.ad_variant_id, a.scope_id) for a in allocations}
    rejected = []
    for cand in bundle.candidates:
        if (cand.ad_id, cand.scope_id) in allocated:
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
