"""Audit-only decision diagnostics.

The audit never changes an allocation or a reported metric. It adds evidence
sufficiency, uncertainty, and risk flags to ``Plan.trace`` so an operator can
see how strongly each funded placement is supported before acting on it.
"""
from __future__ import annotations

import math
from typing import Optional

from .domain import Allocation, EvidenceBundle, Status


def build_decision_audit(
    bundle: EvidenceBundle,
    allocations: list[Allocation],
    unallocated: float,
    comparisons: list[dict],
) -> dict:
    request = bundle.request
    index = bundle.candidate_index()
    analyzed = [c for c in comparisons if c.get("status") == "analyzed"]
    proposed = [c for c in comparisons if c.get("status") == "proposed"]

    rows = []
    for allocation in allocations:
        candidate = index.get((allocation.ad_variant_id, allocation.scope_id))
        if candidate is None:
            rows.append(
                {
                    "ad_variant_id": allocation.ad_variant_id,
                    "scope_id": allocation.scope_id,
                    "allocation_usd": allocation.allocation_usd,
                    "evidence_grade": "C",
                    "risk_flags": ["missing_candidate_evidence"],
                }
            )
            continue
        rows.append(_allocation_audit(request, candidate, allocation, bool(analyzed)))

    funded = len(allocations)
    allocation_usd = round(sum(a.allocation_usd for a in allocations), 2)
    total_budget = round(float(request.budget_usd), 2)
    confirmed_primary = sum(c.primary.status == Status.CONFIRMED for c in bundle.candidates)
    confirmed_secondary = sum(c.secondary.status == Status.CONFIRMED for c in bundle.candidates)
    fundable = sum(c.fundable for c in bundle.candidates)
    pending = sum(
        c.primary.status in (Status.PENDING, Status.PARTIAL_WINDOW)
        or c.secondary.status in (Status.PENDING, Status.PARTIAL_WINDOW)
        for c in bundle.candidates
    )

    flags: list[str] = []
    if not allocations:
        flags.append("no_funded_placements")
    if analyzed:
        flags.append("completed_experiment_available")
    elif allocations:
        flags.append("observational_only")
    if proposed:
        flags.append("proposed_test_available")
    if unallocated > 0.011:
        flags.append("budget_unallocated")
    if pending:
        flags.append("pending_or_partial_reports")
    grades = [row.get("evidence_grade") for row in rows]
    if "C" in grades:
        flags.append("at_least_one_grade_c_allocation")
    elif rows and all(grade == "A" for grade in grades):
        flags.append("all_allocations_grade_a")

    return {
        "as_of": request.as_of,
        "objective": request.objective.value,
        "budget_usd": total_budget,
        "allocated_usd": allocation_usd,
        "unallocated_usd": round(unallocated, 2),
        "allocation_rate": _ratio(allocation_usd, total_budget),
        "eligible_scopes": len(bundle.eligible_scopes),
        "candidate_placements": len(bundle.candidates),
        "confirmed_primary": confirmed_primary,
        "confirmed_secondary": confirmed_secondary,
        "fundable_placements": fundable,
        "pending_or_partial": pending,
        "completed_comparisons": len(analyzed),
        "proposed_comparisons": len(proposed),
        "funded_placements": funded,
        "evidence_grade_counts": {
            grade: grades.count(grade) for grade in ("A", "B", "C")
        },
        "flags": flags,
        "allocations": rows,
        "note": (
            "Audit metadata only. The approved allocation is unchanged. "
            "Intervals are descriptive, not causal incrementality estimates."
        ),
    }


def _allocation_audit(
    request,
    candidate,
    allocation: Allocation,
    has_completed_experiment: bool,
) -> dict:
    num = candidate.context.get("secondary_numerator")
    den = candidate.context.get("secondary_denominator")
    interval = _wilson_interval(num, den)
    secondary_value = candidate.secondary.value
    margin = _margin(
        secondary_value,
        request.secondary_limit_pct,
        request.secondary_operator,
    )
    flags: list[str] = []

    if candidate.primary.status != Status.CONFIRMED:
        flags.append(f"primary_{candidate.primary.status.value}")
    if candidate.secondary.status != Status.CONFIRMED:
        flags.append(f"secondary_{candidate.secondary.status.value}")
    if len(candidate.delivery_ids) <= 1:
        flags.append("single_delivery")
    if candidate.outcomes is not None and candidate.outcomes < 5:
        flags.append("low_outcome_count")
    if candidate.spend_usd < 50:
        flags.append("low_observed_spend")
    if margin is not None and margin <= 0:
        flags.append("secondary_limit_not_met")
    elif margin is not None and margin <= 2:
        flags.append("secondary_near_limit")
    if interval and _interval_crosses_limit(interval, request.secondary_limit_pct, request.secondary_operator):
        flags.append("secondary_interval_crosses_limit")
    if candidate.cap_usd is not None and allocation.allocation_usd >= candidate.cap_usd - 0.011:
        flags.append("allocation_at_cap")
    if not has_completed_experiment:
        flags.append("no_completed_experiment")

    if any(flag in flags for flag in (
        "primary_pending",
        "primary_partial_window",
        "primary_unavailable",
        "secondary_pending",
        "secondary_partial_window",
        "secondary_unavailable",
        "single_delivery",
        "low_outcome_count",
        "low_observed_spend",
        "secondary_interval_crosses_limit",
    )):
        grade = "C"
    elif has_completed_experiment:
        grade = "A"
    else:
        grade = "B"

    return {
        "ad_variant_id": allocation.ad_variant_id,
        "scope_id": allocation.scope_id,
        "allocation_usd": round(float(allocation.allocation_usd), 2),
        "observed_spend_usd": round(float(candidate.spend_usd), 2),
        "qualifying_outcomes": candidate.outcomes,
        "primary": candidate.primary.to_dict(),
        "secondary": candidate.secondary.to_dict(),
        "secondary_interval_95_pct": (
            [round(interval[0], 2), round(interval[1], 2)] if interval else None
        ),
        "secondary_margin_pct": round(margin, 2) if margin is not None else None,
        "cap_usd": candidate.cap_usd,
        "cap_headroom_usd": (
            round(candidate.cap_usd - allocation.allocation_usd, 2)
            if candidate.cap_usd is not None
            else None
        ),
        "delivery_count": len(candidate.delivery_ids),
        "support_counts": {
            "deliveries": len(candidate.delivery_ids),
            "outcome_reports": len(candidate.outcome_report_ids),
            "secondary_reports": len(candidate.secondary_report_ids),
            "ad_limits": len(candidate.ad_limit_ids),
        },
        "evidence_grade": grade,
        "risk_flags": flags,
    }


def _wilson_interval(
    successes: Optional[int],
    total: Optional[int],
    z: float = 1.96,
) -> Optional[tuple[float, float]]:
    if successes is None or total is None or total <= 0 or successes < 0 or successes > total:
        return None
    p = successes / total
    denominator = 1 + (z * z) / total
    center = (p + (z * z) / (2 * total)) / denominator
    half = z * math.sqrt((p * (1 - p) + (z * z) / (4 * total)) / total) / denominator
    return (max(0.0, (center - half) * 100), min(100.0, (center + half) * 100))


def _margin(value: Optional[float], limit: float, operator: str) -> Optional[float]:
    if value is None:
        return None
    return (float(limit) - float(value)) if operator == "<=" else (float(value) - float(limit))


def _interval_crosses_limit(interval: tuple[float, float], limit: float, operator: str) -> bool:
    low, high = interval
    if operator == "<=":
        return high > float(limit)
    return low < float(limit)


def _ratio(part: float, total: float) -> float:
    return round(part / total, 4) if total else 0.0
