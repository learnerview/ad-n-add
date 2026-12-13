"""Deterministic decision critic.

The critic is a blocking guard for arithmetic, eligibility, and claim-provenance
contradictions that must never reach output. It does not score quality and it
does not use a language model: the same inputs always produce the same issues.
"""
from __future__ import annotations

from dataclasses import dataclass

from .contracts import DecisionIssue, ValidationResult
from .domain import Allocation, EvidenceBundle, Status


@dataclass(frozen=True)
class DecisionCritic:
    bundle: EvidenceBundle

    def review(
        self,
        allocations: list[Allocation],
        unallocated: float,
        decision_metrics: list[dict],
        comparisons: list[dict],
        creative: list[dict],
        evidence_refs: list[dict],
    ) -> ValidationResult:
        request = self.bundle.request
        issues: list[DecisionIssue] = []
        index = self.bundle.candidate_index()
        ref_ids = {
            ref.get("source_id")
            for ref in evidence_refs
            if isinstance(ref, dict) and ref.get("source_id")
        }

        total = sum(float(a.allocation_usd) for a in allocations)
        if abs(total + float(unallocated) - float(request.budget_usd)) > 0.011:
            issues.append(
                DecisionIssue(
                    "critical",
                    "arithmetic",
                    "budget",
                    "Allocations plus unallocated budget do not reconcile to the request budget.",
                    [request.case_id],
                    "Recompute the budget reconciliation before emitting the plan.",
                )
            )
        scope_used: dict[str, float] = {}
        for allocation in allocations:
            candidate = index.get((allocation.ad_variant_id, allocation.scope_id))
            if candidate is None:
                issues.append(
                    DecisionIssue(
                        "critical",
                        "evidence",
                        allocation.ad_variant_id,
                        "Allocation has no eligible candidate evidence.",
                        [allocation.ad_variant_id, allocation.scope_id],
                        "Drop or repair the unsupported allocation.",
                    )
                )
                continue
            if candidate.primary.status != Status.CONFIRMED:
                issues.append(
                    DecisionIssue(
                        "critical",
                        "evidence",
                        allocation.ad_variant_id,
                        f"Primary evidence is {candidate.primary.status.value}, not confirmed.",
                        candidate.outcome_report_ids,
                        "Do not fund an unconfirmed primary result.",
                    )
                )
            if candidate.secondary.status != Status.CONFIRMED or candidate.secondary.meets_limit is not True:
                issues.append(
                    DecisionIssue(
                        "critical",
                        "decision",
                        allocation.ad_variant_id,
                        "Secondary evidence is unsettled or breaches the client limit.",
                        candidate.secondary_report_ids,
                        "Do not fund a placement that cannot prove the secondary limit.",
                    )
                )
            scope_used[allocation.scope_id] = scope_used.get(allocation.scope_id, 0.0) + float(
                allocation.allocation_usd
            )
        for scope_id, amount in scope_used.items():
            scope = self.bundle.scopes_by_id.get(scope_id)
            if scope is not None and scope.max_spend_usd is not None and amount > float(scope.max_spend_usd) + 0.011:
                issues.append(
                    DecisionIssue(
                        "critical",
                        "decision",
                        scope_id,
                        "Aggregate allocation exceeds the scope cap.",
                        [scope_id],
                        "Reduce the funded amount within the scope cap.",
                    )
                )

        metric_keys = {
            (metric.get("ad_variant_id"), (metric.get("scope") or {}).get("scope_id"))
            for metric in decision_metrics
            if isinstance(metric, dict) and isinstance(metric.get("scope"), dict)
        }
        for allocation in allocations:
            if (allocation.ad_variant_id, allocation.scope_id) not in metric_keys:
                issues.append(
                    DecisionIssue(
                        "critical",
                        "reasoning",
                        allocation.ad_variant_id,
                        "Allocation is missing its decision metric entry.",
                        [allocation.ad_variant_id],
                        "Emit the independently computed decision metric.",
                    )
                )

        for comparison in comparisons:
            if comparison.get("status") == "analyzed":
                cid = comparison.get("comparison_id")
                if cid and cid not in ref_ids:
                    issues.append(
                        DecisionIssue(
                            "critical",
                            "provenance",
                            str(cid),
                            "Completed comparison is not cited in evidence_refs.",
                            [str(cid)],
                            "Cite the comparison record.",
                        )
                    )
            elif comparison.get("status") == "proposed":
                if not str(comparison.get("decision_rule") or "").strip():
                    issues.append(
                        DecisionIssue(
                            "critical",
                            "reasoning",
                            "proposed test",
                            "Proposed comparison has no decision rule.",
                            [],
                            "State the switching rule before proposing the test.",
                        )
                    )
        for rec in creative:
            source_id = rec.get("source_id")
            if not source_id or source_id not in ref_ids:
                issues.append(
                    DecisionIssue(
                        "critical",
                        "provenance",
                        str(rec.get("ad_variant_id") or "creative"),
                        "Creative recommendation is not backed by a cited source record.",
                        [str(source_id or "")],
                        "Cite the linked asset, segment, or ad record.",
                    )
                )
        for issue in issues:
            if not issue.required_action:
                issue.required_action = "Repair the contradiction before output."

        result = ValidationResult(case_id=request.case_id)
        result.issues = [issue.explanation for issue in issues]
        if any(issue.critical for issue in issues):
            result.decision = "fail"
        if any(issue.category == "evidence" for issue in issues):
            result.evidence = "fail"
        if any(issue.category in ("reasoning", "arithmetic", "provenance") for issue in issues):
            result.reasoning = "fail"
        result.details = [issue.to_dict() for issue in issues]
        return result


__all__ = ["DecisionCritic"]
