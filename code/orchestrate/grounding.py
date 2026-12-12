"""Hard evidence-grounding checks.

A plan is not emitted unless each funded placement has the source records that
support its spend, outcome, secondary rate, and effective cap. The checks also
require every creative and completed-comparison claim to have a reference and
require the rationale to name each funded ad and scope. This is intentionally
separate from the evaluator: the pipeline refuses an ungrounded plan, and the
evaluator independently verifies the emitted one.
"""
from __future__ import annotations

from .domain import Allocation, EvidenceBundle, Status


class GroundingError(ValueError):
    """The plan contains a decision or claim without supporting evidence."""


def assert_grounded(
    bundle: EvidenceBundle,
    allocations: list[Allocation],
    comparisons: list[dict],
    creative: list[dict],
    evidence_refs: list[dict],
    rationale: str,
) -> None:
    issues: list[str] = []
    refs = {
        ref.get("source_id"): ref.get("detail")
        for ref in evidence_refs
        if isinstance(ref, dict) and ref.get("source_id")
    }
    if not refs:
        raise GroundingError("no evidence references were emitted")
    if any(not detail for detail in refs.values()):
        issues.append("an evidence reference has no detail")
    if len(refs) != len(evidence_refs):
        issues.append("evidence references are duplicated or malformed")

    request = bundle.request
    if request.case_id not in refs:
        issues.append("request context is not cited")

    index = bundle.candidate_index()
    text = rationale or ""
    for allocation in allocations:
        candidate = index.get((allocation.ad_variant_id, allocation.scope_id))
        if candidate is None:
            issues.append(f"{allocation.ad_variant_id}/{allocation.scope_id} has no candidate evidence")
            continue
        if candidate.primary.status == Status.CONFIRMED:
            if not (set(candidate.outcome_report_ids) & set(refs)):
                issues.append(
                    f"{allocation.ad_variant_id}/{allocation.scope_id} has no outcome-report ref"
                )
        if not (set(candidate.secondary_report_ids) & set(refs)):
            issues.append(
                f"{allocation.ad_variant_id}/{allocation.scope_id} has no secondary-report ref"
            )
        cap = candidate.cap_usd
        if cap is not None and allocation.allocation_usd >= cap - 0.011:
            if allocation.scope_id not in refs and not (set(candidate.ad_limit_ids) & set(refs)):
                issues.append(
                    f"{allocation.ad_variant_id}/{allocation.scope_id} has no binding-cap ref"
                )
        if candidate.secondary.status != Status.CONFIRMED:
            if not (set(candidate.delivery_ids) & set(refs)):
                issues.append(
                    f"{allocation.ad_variant_id}/{allocation.scope_id} has no delivery ref"
                )
        if candidate.primary.status != Status.CONFIRMED:
            issues.append(f"{allocation.ad_variant_id}/{allocation.scope_id} primary is not confirmed")
        if candidate.secondary.status != Status.CONFIRMED or candidate.secondary.meets_limit is not True:
            issues.append(f"{allocation.ad_variant_id}/{allocation.scope_id} secondary is not compliant")
        if allocation.ad_variant_id not in text:
            issues.append(f"rationale does not name {allocation.ad_variant_id}")
        scope = bundle.scopes_by_id.get(allocation.scope_id)
        if scope and scope.region not in text:
            issues.append(f"rationale does not name {scope.region}")

    for rec in creative:
        source_id = rec.get("source_id")
        if source_id and source_id not in refs:
            issues.append(f"creative source {source_id} is not cited")
        if not rec.get("proposed_change"):
            issues.append("creative recommendation has no proposed change")

    for comparison in comparisons:
        if comparison.get("status") == "analyzed":
            comparison_id = comparison.get("comparison_id")
            if not comparison_id or comparison_id not in refs:
                issues.append(f"completed comparison {comparison_id} is not cited")
        if comparison.get("status") == "proposed" and not comparison.get("decision_rule"):
            issues.append("proposed comparison has no decision rule")

    if not text.strip():
        issues.append("rationale is empty")

    if issues:
        raise GroundingError("; ".join(issues[:8]))
