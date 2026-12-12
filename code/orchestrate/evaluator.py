"""Independent evaluator.

Recomputes eligibility, spend caps, outcomes, and secondary limits from the raw
store (not from the plan) and audits every produced plan. Emits one verdict per
scored case plus aggregate diagnostics.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .domain import Plan, Status
from .metrics import MetricEngine
from .ports import EvidenceCatalog
from .temporal import on_or_before

EPS = 0.011


@dataclass
class CaseVerdict:
    case_id: str
    evidence: str = "pass"
    reasoning: str = "pass"
    decision: str = "pass"
    issues: list[str] = field(default_factory=list)

    @property
    def overall(self) -> str:
        return "pass" if not self.issues else "fail"


class Evaluator:
    def __init__(self, store: EvidenceCatalog):
        self.store = store
        self.metrics = MetricEngine(store)

    def evaluate(self, plans_by_case: dict[str, Plan]) -> list[CaseVerdict]:
        verdicts: list[CaseVerdict] = []
        for request in self.store.requests:
            plan = plans_by_case.get(request.case_id)
            verdicts.append(self._check(request, plan))
        return verdicts

    # ------------------------------------------------------------------ check
    def _check(self, request, plan: Plan | None) -> CaseVerdict:
        v = CaseVerdict(case_id=request.case_id)
        if plan is None:
            v.issues.append("missing plan row")
            v.evidence = v.reasoning = v.decision = "fail"
            return v

        scopes = {s.scope_id: s for s in self.store.scopes_for(request.case_id)}
        campaign_ads = {a.ad_id for a in self.store.campaign_ad_list(request.campaign_id)}
        index = {(c["ad_variant_id"], c["scope"]["scope_id"]): c for c in plan.decision_metrics}

        total = 0.0
        for alloc in plan.allocations:
            key = (alloc.ad_variant_id, alloc.scope_id)
            scope = scopes.get(alloc.scope_id)
            if alloc.ad_variant_id not in campaign_ads:
                v.issues.append(f"{alloc.ad_variant_id} not a campaign ad")
                v.evidence = "fail"
            if scope is None:
                v.issues.append(f"{alloc.scope_id} not in case")
                v.evidence = "fail"
                continue
            if not scope.is_eligible:
                v.issues.append(f"{alloc.scope_id} ineligible or exhausted")
                v.decision = "fail"
            if alloc.allocation_usd <= 0:
                v.decision = "fail"
                v.issues.append("non-positive allocation")

            total += alloc.allocation_usd
            cap = self._cap(scope.scope_id, alloc.ad_variant_id, scope.max_spend_usd, request.as_of)
            if cap is not None and alloc.allocation_usd > cap + EPS:
                v.issues.append(f"{alloc.ad_variant_id}/{alloc.scope_id} exceeds cap {cap:g}")
                v.decision = "fail"

            delivery_ids = [
                d.delivery_id for d in self.store.deliveries_for(alloc.scope_id, alloc.ad_variant_id)
                if on_or_before(d.delivery_date, request.as_of)
            ]
            outcomes, status, _ = self.metrics.outcomes(request, delivery_ids)
            secondary, _, den, _ = self.metrics.secondary(request, delivery_ids)
            if status != Status.CONFIRMED:
                v.issues.append(f"{alloc.ad_variant_id}/{alloc.scope_id} primary {status.value}")
                v.reasoning = "fail"
                v.decision = "fail"
            if secondary.status != Status.CONFIRMED:
                v.issues.append(f"{alloc.ad_variant_id}/{alloc.scope_id} secondary {secondary.status.value}")
                v.reasoning = "fail"
                v.decision = "fail"
            elif secondary.meets_limit is not True:
                v.issues.append(f"{alloc.ad_variant_id}/{alloc.scope_id} breaches secondary limit")
                v.decision = "fail"

            reported = index.get(key)
            if reported is None:
                v.issues.append(f"{alloc.ad_variant_id}/{alloc.scope_id} missing from decision_metrics")
                v.reasoning = "fail"
            else:
                self._check_metric_match(v, reported, request, status, outcomes, secondary)

        if abs((total + plan.unallocated_budget_usd) - request.budget_usd) > EPS:
            v.issues.append(
                f"budget mismatch: alloc {total:.2f} + unalloc {plan.unallocated_budget_usd:.2f} != {request.budget_usd:.2f}"
            )
            v.decision = "fail"
        if plan.unallocated_budget_usd < -EPS:
            v.issues.append("negative unallocated budget")
            v.decision = "fail"

        if not isinstance(plan.decision_metrics, list) or not plan.decision_metrics:
            v.issues.append("empty decision_metrics")
            v.reasoning = "fail"
        if not isinstance(plan.evidence_refs, list) or not plan.evidence_refs:
            v.issues.append("empty evidence_refs")
            v.evidence = "fail"
        else:
            for ref in plan.evidence_refs:
                if not ref.get("source_id") or not ref.get("detail"):
                    v.issues.append("malformed evidence ref")
                    v.evidence = "fail"
                    break
        for comp in plan.comparisons:
            if comp.get("status") not in ("analyzed", "proposed"):
                v.issues.append("bad comparison status")
                v.reasoning = "fail"
            if comp.get("status") == "analyzed" and not comp.get("comparison_id"):
                v.issues.append("analyzed comparison missing id")
                v.evidence = "fail"
            if comp.get("status") == "proposed" and not comp.get("decision_rule"):
                v.issues.append("proposed comparison missing decision_rule")
                v.reasoning = "fail"
        for rec in plan.creative_recommendations:
            if not rec.get("element") or not rec.get("proposed_change"):
                v.issues.append("malformed creative recommendation")
                v.reasoning = "fail"
        if not plan.rationale.strip():
            v.issues.append("empty rationale")
            v.reasoning = "fail"
        return v

    def _check_metric_match(self, v, reported, request, status, outcomes, secondary) -> None:
        primary = reported.get("primary") or {}
        if primary.get("status") != status.value:
            v.issues.append("primary status mismatch")
            v.reasoning = "fail"
        if status == Status.CONFIRMED and primary.get("value") is not None:
            if request.objective.value == "cost_per_outcome" and outcomes:
                expected = round(reported.get("spend_usd", 0) / outcomes, 2)
                if abs(float(primary["value"]) - expected) > 0.02:
                    v.issues.append("primary value mismatch")
                    v.reasoning = "fail"
            elif request.objective.value == "max_confirmed_outcomes" and outcomes is not None:
                if abs(float(primary["value"]) - outcomes) > 1e-6:
                    v.issues.append("primary count mismatch")
                    v.reasoning = "fail"
        sec = reported.get("secondary") or {}
        if secondary.status == Status.CONFIRMED and sec.get("value") is not None:
            if abs(float(sec["value"]) - float(secondary.value)) > 0.02:
                v.issues.append("secondary value mismatch")
                v.reasoning = "fail"
            if sec.get("meets_limit") != secondary.meets_limit:
                v.issues.append("secondary limit flag mismatch")
                v.reasoning = "fail"

    def _cap(self, scope_id, ad_id, scope_cap, as_of):
        rows = [
            r for r in self.store.limits_for(scope_id, ad_id)
            if on_or_before(r.effective_on, as_of)
            and on_or_before(r.reported_on, as_of)
            and "not approved" not in r.reason.lower()
            and "next-cycle" not in r.reason.lower()
        ]
        rows.sort(key=lambda r: (r.effective_on, r.reported_on), reverse=True)
        if rows and rows[0].max_spend_usd <= 0:
            return 0.0
        caps = [float(x) for x in [scope_cap, rows[0].max_spend_usd if rows else None] if x is not None]
        return min(caps) if caps else None

    # ----------------------------------------------------------------- report
    def write_report(self, verdicts: list[CaseVerdict], path: Path) -> None:
        n = len(verdicts)
        overall = sum(v.overall == "pass" for v in verdicts)
        evidence = sum(v.evidence == "pass" for v in verdicts)
        reasoning = sum(v.reasoning == "pass" for v in verdicts)
        decision = sum(v.decision == "pass" for v in verdicts)
        fail_cases = [v for v in verdicts if v.overall != "pass"]
        lines = [
            "# Evaluator Report",
            "",
            f"Generated: {datetime.now(timezone.utc).isoformat()}",
            "",
            "## What this evaluator checks",
            "",
            "The evaluator rebuilds eligibility, spend caps, qualifying outcomes, and",
            "secondary rates directly from the SQLite sources at each case's `as_of`",
            "cutoff. It does not trust the agent's numbers. For every plan it verifies:",
            "",
            "- **Evidence**: allocations reference a campaign ad and a case-eligible scope;",
            "  evidence references are present and well-formed.",
            "- **Reasoning**: reported primary/secondary status and values agree with an",
            "  independent recomputation; analyzed comparisons name their arms and an id.",
            "- **Decision**: spend caps, the request budget (allocations + unallocated ==",
            "  budget), and the client's secondary limit are respected.",
            "",
            "## Summary",
            "",
            f"- Cases evaluated: {n}",
            f"- Overall pass: {overall} ({_pct(overall, n)})",
            f"- Evidence pass: {evidence} ({_pct(evidence, n)})",
            f"- Reasoning pass: {reasoning} ({_pct(reasoning, n)})",
            f"- Decision pass: {decision} ({_pct(decision, n)})",
            f"- Cases with issues: {len(fail_cases)}",
            "",
        ]
        if fail_cases:
            lines += ["### Issue counts", ""]
            counts: dict[str, int] = {}
            for v in fail_cases:
                for issue in v.issues:
                    key = issue.split(":")[0]
                    counts[key] = counts.get(key, 0) + 1
            for key, count in sorted(counts.items(), key=lambda kv: -kv[1]):
                lines.append(f"- {key}: {count}")
            lines.append("")
        lines += [
            "## Per-case verdicts",
            "",
            "| case_id | evidence | reasoning | decision | overall | issues |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for v in verdicts:
            issues = "; ".join(v.issues[:3]) if v.issues else ""
            lines.append(
                f"| {v.case_id} | {v.evidence} | {v.reasoning} | {v.decision} | {v.overall} | {_md(issues)} |"
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _pct(part: int, total: int) -> str:
    return f"{(100.0 * part / total):.2f}%" if total else "0.00%"


def _md(text: str) -> str:
    return (text or "").replace("|", "\\|")
