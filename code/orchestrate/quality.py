"""Measured quality metrics for the campaign-planning agent.

Allocation is a constrained set-selection problem, not a single-label
classification problem. For comparison with the published worked examples,
this report includes micro-F1 over funded ``(case_id, ad_id, scope_id)``
placements, exact plan match, budget error, metric agreement, and
comparison/creative/evidence coverage. These are compatibility checks against
examples available during development, not held-out performance estimates.

The challenge supplies ``sample_output.csv`` as worked examples. Hidden scored
requests have no gold labels available to the participant, so this module
never presents full-run output as accuracy.
"""
from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping

from .domain import Plan, Request
from .io_utils import COLUMNS


@dataclass
class Counts:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0

    @property
    def total(self) -> int:
        return self.tp + self.fp + self.fn + self.tn

    @property
    def precision(self) -> float:
        return _ratio(self.tp, self.tp + self.fp, empty=1.0 if self.fn == 0 else 0.0)

    @property
    def recall(self) -> float:
        return _ratio(self.tp, self.tp + self.fn, empty=1.0)

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return _ratio(2 * p * r, p + r, empty=1.0)

    @property
    def accuracy(self) -> float:
        return _ratio(self.tp + self.tn, self.total, empty=1.0)

    @property
    def jaccard(self) -> float:
        return _ratio(self.tp, self.tp + self.fp + self.fn, empty=1.0)


@dataclass
class Accuracy:
    correct: int = 0
    total: int = 0

    def add(self, ok: bool) -> None:
        self.total += 1
        self.correct += int(bool(ok))

    @property
    def value(self) -> float:
        return _ratio(self.correct, self.total, empty=1.0)


@dataclass
class RunSummary:
    cases: int = 0
    allocations: int = 0
    decision_metrics: int = 0
    creative_recommendations: int = 0
    comparisons: int = 0
    evidence_refs: int = 0
    total_budget_usd: float = 0.0
    allocated_usd: float = 0.0
    unallocated_usd: float = 0.0
    budget_reconciled: int = 0
    contract_pass: int = 0
    duplicate_case_ids: int = 0


@dataclass
class QualityReport:
    gold_cases: int = 0
    generated_cases: int = 0
    contract_pass: int = 0
    allocation: Counts = field(default_factory=Counts)
    allocation_classification: Counts = field(default_factory=Counts)
    allocation_exact_cases: int = 0
    amount_exact: int = 0
    amount_compared: int = 0
    amount_abs_error: float = 0.0
    unallocated_exact: int = 0
    unallocated_abs_error: float = 0.0
    budget_reconciled: int = 0
    decision_keys: Counts = field(default_factory=Counts)
    primary_status: Accuracy = field(default_factory=Accuracy)
    primary_value: Accuracy = field(default_factory=Accuracy)
    secondary_status: Accuracy = field(default_factory=Accuracy)
    secondary_value: Accuracy = field(default_factory=Accuracy)
    meets_limit: Accuracy = field(default_factory=Accuracy)
    comparison_ids: Counts = field(default_factory=Counts)
    comparison_status_exact: int = 0
    proposed_count_exact: int = 0
    creative_elements: Counts = field(default_factory=Counts)
    creative_surfaces: Counts = field(default_factory=Counts)
    creative_ads: Counts = field(default_factory=Counts)
    creative_presence_exact: int = 0
    evidence_sources: Counts = field(default_factory=Counts)
    rationale_present: int = 0
    full_run: RunSummary = field(default_factory=RunSummary)
    evaluator_passed: int | None = None
    evaluator_total: int | None = None

    @property
    def amount_exact_rate(self) -> float:
        return _ratio(self.amount_exact, self.amount_compared, empty=1.0)

    @property
    def amount_mae(self) -> float:
        return _ratio(self.amount_abs_error, self.amount_compared, empty=0.0)

    @property
    def exact_plan_rate(self) -> float:
        return _ratio(self.allocation_exact_cases, self.gold_cases, empty=0.0)

    @property
    def unallocated_exact_rate(self) -> float:
        return _ratio(self.unallocated_exact, self.gold_cases, empty=0.0)

    @property
    def reconciliation_rate(self) -> float:
        return _ratio(self.budget_reconciled, self.gold_cases, empty=0.0)

    @property
    def comparison_status_rate(self) -> float:
        return _ratio(self.comparison_status_exact, self.gold_cases, empty=0.0)

    @property
    def proposed_count_rate(self) -> float:
        return _ratio(self.proposed_count_exact, self.gold_cases, empty=0.0)

    @property
    def creative_presence_rate(self) -> float:
        return _ratio(self.creative_presence_exact, self.gold_cases, empty=0.0)

    @property
    def rationale_rate(self) -> float:
        return _ratio(self.rationale_present, self.gold_cases, empty=0.0)


def read_gold(path: Path) -> dict[str, dict]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return {row["case_id"]: row for row in csv.DictReader(fh)}


def compare_to_gold(
    plans: Mapping[str, Plan],
    gold_rows: Mapping[str, dict],
    candidate_universe: Mapping[str, Iterable[tuple[str, str]]] | None = None,
) -> QualityReport:
    """Compare generated plans to worked sample plans using exact contracts."""
    report = QualityReport(gold_cases=len(gold_rows), generated_cases=len(plans))
    for case_id, row in gold_rows.items():
        plan = plans.get(case_id)
        if plan is None:
            continue
        report.contract_pass += int(_contract_ok(plan))
        report.rationale_present += int(bool(plan.rationale.strip()))

        gold_alloc = _gold_allocations(row)
        pred_alloc = _plan_allocations(plan)
        gold_keys = set(gold_alloc)
        pred_keys = set(pred_alloc)
        _add_set_match(report.allocation, gold_keys, pred_keys)
        report.allocation_exact_cases += int(gold_keys == pred_keys)

        for key in gold_keys & pred_keys:
            expected = gold_alloc[key]
            actual = pred_alloc[key]
            error = abs(float(expected) - float(actual))
            report.amount_compared += 1
            report.amount_abs_error += error
            report.amount_exact += int(error <= 0.011)

        expected_unallocated = float(row["unallocated_budget_usd"])
        unallocated_error = abs(expected_unallocated - float(plan.unallocated_budget_usd))
        report.unallocated_abs_error += unallocated_error
        report.unallocated_exact += int(unallocated_error <= 0.011)
        budget = sum(gold_alloc.values()) + expected_unallocated
        allocated = sum(pred_alloc.values())
        report.budget_reconciled += int(
            abs(allocated + float(plan.unallocated_budget_usd) - budget) <= 0.011
        )

        gold_metrics = _gold_decision_metrics(row)
        pred_metrics = _plan_decision_metrics(plan)
        gold_metric_keys = set(gold_metrics)
        pred_metric_keys = set(pred_metrics)
        _add_set_match(report.decision_keys, gold_metric_keys, pred_metric_keys)

        classification_universe = set(gold_metric_keys)
        if candidate_universe is not None:
            classification_universe.update(candidate_universe.get(case_id, ()))
        else:
            classification_universe.update(pred_metric_keys)
        classification_universe.update(gold_keys)
        classification_universe.update(pred_keys)
        for key in classification_universe:
            expected_positive = key in gold_keys
            actual_positive = key in pred_keys
            if expected_positive and actual_positive:
                report.allocation_classification.tp += 1
            elif actual_positive:
                report.allocation_classification.fp += 1
            elif expected_positive:
                report.allocation_classification.fn += 1
            else:
                report.allocation_classification.tn += 1

        for key in gold_metric_keys & pred_metric_keys:
            expected = gold_metrics[key]
            actual = pred_metrics[key]
            report.primary_status.add(
                expected.get("primary", {}).get("status") == actual.get("primary", {}).get("status")
            )
            report.primary_value.add(
                _same_number(expected.get("primary", {}).get("value"), actual.get("primary", {}).get("value"))
            )
            expected_secondary = expected.get("secondary") or {}
            actual_secondary = actual.get("secondary") or {}
            report.secondary_status.add(expected_secondary.get("status") == actual_secondary.get("status"))
            report.secondary_value.add(
                _same_number(expected_secondary.get("value"), actual_secondary.get("value"))
            )
            report.meets_limit.add(
                expected_secondary.get("meets_limit") == actual_secondary.get("meets_limit")
            )

        gold_comparisons = json.loads(row["comparisons_json"])
        gold_ids = {c["comparison_id"] for c in gold_comparisons if c.get("status") == "analyzed" and c.get("comparison_id")}
        pred_ids = {c.get("comparison_id") for c in plan.comparisons if c.get("status") == "analyzed" and c.get("comparison_id")}
        _add_set_match(report.comparison_ids, gold_ids, pred_ids)
        report.comparison_status_exact += int(
            [c.get("status") for c in gold_comparisons] == [c.get("status") for c in plan.comparisons]
        )
        gold_proposed = sum(1 for c in gold_comparisons if c.get("status") == "proposed")
        pred_proposed = sum(1 for c in plan.comparisons if c.get("status") == "proposed")
        report.proposed_count_exact += int(gold_proposed == pred_proposed)

        gold_creative = json.loads(row["creative_recommendations_json"])
        gold_creative_keys = {(c.get("ad_variant_id"), c.get("element")) for c in gold_creative}
        pred_creative_keys = {
            (c.get("ad_variant_id"), c.get("element")) for c in plan.creative_recommendations
        }
        _add_set_match(report.creative_elements, gold_creative_keys, pred_creative_keys)
        _add_set_match(
            report.creative_surfaces,
            {(ad, _creative_surface(element)) for ad, element in gold_creative_keys},
            {(ad, _creative_surface(element)) for ad, element in pred_creative_keys},
        )
        gold_creative_ads = {c.get("ad_variant_id") for c in gold_creative}
        pred_creative_ads = {c.get("ad_variant_id") for c in plan.creative_recommendations}
        _add_set_match(report.creative_ads, gold_creative_ads, pred_creative_ads)
        report.creative_presence_exact += int(bool(gold_creative) == bool(plan.creative_recommendations))

        gold_sources = {r["source_id"] for r in json.loads(row["evidence_refs_json"])}
        pred_sources = {r.get("source_id") for r in plan.evidence_refs if r.get("source_id")}
        _add_set_match(report.evidence_sources, gold_sources, pred_sources)

    return report


def summarize_plans(
    plans: Iterable[Plan],
    requests: Iterable[Request] | None = None,
) -> RunSummary:
    plan_list = list(plans.values()) if isinstance(plans, Mapping) else list(plans)
    request_by_case = {request.case_id: request for request in requests or []}
    summary = RunSummary(cases=len(plan_list))
    seen: set[str] = set()
    for plan in plan_list:
        if plan.case_id in seen:
            summary.duplicate_case_ids += 1
        seen.add(plan.case_id)
        summary.allocations += len(plan.allocations)
        summary.decision_metrics += len(plan.decision_metrics)
        summary.creative_recommendations += len(plan.creative_recommendations)
        summary.comparisons += len(plan.comparisons)
        summary.evidence_refs += len(plan.evidence_refs)
        allocated = sum(float(a.allocation_usd) for a in plan.allocations)
        summary.allocated_usd += allocated
        summary.unallocated_usd += float(plan.unallocated_budget_usd)
        request = request_by_case.get(plan.case_id)
        if request is not None:
            summary.total_budget_usd += float(request.budget_usd)
            summary.budget_reconciled += int(
                abs(allocated + float(plan.unallocated_budget_usd) - float(request.budget_usd)) <= 0.011
            )
        summary.contract_pass += int(_contract_ok(plan))
    return summary


def write_report(
    report: QualityReport,
    path: Path,
    *,
    run_summary: RunSummary | None = None,
) -> None:
    """Write a deterministic markdown report suitable for the submission."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    full = run_summary or report.full_run
    lines = [
        "# Quality Metrics",
        "",
        "Allocation is a constrained set-selection problem, not a single-label",
        "classification problem. For comparison with the supplied worked",
        "examples, we report **micro-F1 over funded `(case_id, ad_id, scope_id)` placements**,",
        "plus exact plan match, budget error, metric accuracy, and other coverage checks.",
        "The worked examples are not a holdout and these scores do not estimate generalization.",
        "",
        "## Worked-example regression (not a holdout)",
        "",
        f"- Published worked examples: {report.gold_cases}",
        f"- Generated cases: {report.generated_cases}",
        f"- Contract-valid plans: {report.contract_pass}/{report.gold_cases}",
        f"- Rationale present: {report.rationale_rate:.2%}",
        "",
        "| Metric | Precision | Recall | F1 | Jaccard |",
        "| --- | ---: | ---: | ---: | ---: |",
        _prf_row("Funded placement selection", report.allocation),
        _prf_row("Decision-metric placement keys", report.decision_keys),
        _prf_row("Completed comparison IDs", report.comparison_ids),
        _prf_row("Creative target ad", report.creative_ads),
        _prf_row("Creative element surface", report.creative_surfaces),
        _prf_row("Creative element wording", report.creative_elements),
        _prf_row("Evidence source IDs", report.evidence_sources),
        "",
        "| Classification check | Accuracy | Precision | Recall | F1 |",
        "| --- | ---: | ---: | ---: | ---: |",
        _classification_row("Funded vs unfunded candidate placement", report.allocation_classification),
        "",
        "| Quality check | Result |",
        "| --- | ---: |",
        f"| Exact allocation-set match | {report.allocation_exact_cases}/{report.gold_cases} ({report.exact_plan_rate:.2%}) |",
        f"| Exact allocation amount | {report.amount_exact}/{report.amount_compared} ({report.amount_exact_rate:.2%}) |",
        f"| Allocation amount MAE | ${report.amount_mae:.2f} |",
        f"| Exact unallocated budget | {report.unallocated_exact}/{report.gold_cases} ({report.unallocated_exact_rate:.2%}) |",
        f"| Unallocated budget MAE | ${_mean(report.unallocated_abs_error, report.gold_cases):.2f} |",
        f"| Budget reconciliation | {report.budget_reconciled}/{report.gold_cases} ({report.reconciliation_rate:.2%}) |",
        f"| Primary status accuracy | {report.primary_status.value:.2%} ({report.primary_status.correct}/{report.primary_status.total}) |",
        f"| Primary value accuracy | {report.primary_value.value:.2%} ({report.primary_value.correct}/{report.primary_value.total}) |",
        f"| Secondary status accuracy | {report.secondary_status.value:.2%} ({report.secondary_status.correct}/{report.secondary_status.total}) |",
        f"| Secondary value accuracy | {report.secondary_value.value:.2%} ({report.secondary_value.correct}/{report.secondary_value.total}) |",
        f"| Secondary limit-flag accuracy | {report.meets_limit.value:.2%} ({report.meets_limit.correct}/{report.meets_limit.total}) |",
        f"| Comparison status sequence | {report.comparison_status_exact}/{report.gold_cases} ({report.comparison_status_rate:.2%}) |",
        f"| Proposed-comparison count | {report.proposed_count_exact}/{report.gold_cases} ({report.proposed_count_rate:.2%}) |",
        f"| Creative presence | {report.creative_presence_exact}/{report.gold_cases} ({report.creative_presence_rate:.2%}) |",
        "",
        "Notes: values compare within $0.01; metric values within 0.02. Creative",
        "wording is strict, so semantically equivalent labels count as a miss;",
        "the normalized creative-surface row measures whether the recommended",
        "medium and target ad agree. Evidence references use a claim-scoped",
        "high-precision policy: outcome and secondary reports support metric",
        "claims, binding caps support amounts, and delivery records are cited",
        "only when they explain an unsettled alternative or a requested delivery.",
        "Worked-plan metrics are regression checks, not guarantees that a model",
        "will reproduce the same actions. Agentic priorities and prose may vary;",
        "review the execution trace and usage report to identify the planner mode.",
        "",
        "## Full scored run",
        "",
        f"- Cases: {full.cases}",
        f"- Unique case IDs: {full.cases - full.duplicate_case_ids}/{full.cases}",
        f"- Contract-valid plans: {full.contract_pass}/{full.cases}",
        f"- Allocations: {full.allocations}",
        f"- Decision metrics: {full.decision_metrics}",
        f"- Creative recommendations: {full.creative_recommendations}",
        f"- Comparisons: {full.comparisons}",
        f"- Evidence references: {full.evidence_refs}",
        f"- Requested budget: ${full.total_budget_usd:,.2f}",
        f"- Allocated: ${full.allocated_usd:,.2f}",
        f"- Unallocated: ${full.unallocated_usd:,.2f}",
        f"- Budget reconciliation: {full.budget_reconciled}/{full.cases}",
    ]
    if report.evaluator_passed is not None and report.evaluator_total:
        lines.append(
            f"- Independent evaluator: {report.evaluator_passed}/{report.evaluator_total} "
            f"({_ratio(report.evaluator_passed, report.evaluator_total):.2%})"
        )
    lines += [
        "",
        "Full-run rows are **not** scored as accuracy because no hidden gold labels",
        "are available to the participant. They are checked for contract validity,",
        "budget reconciliation, eligibility/caps, and the independent evaluator.",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def _prf_row(label: str, counts: Counts) -> str:
    return (
        f"| {label} | {counts.precision:.2%} | {counts.recall:.2%} | "
        f"{counts.f1:.2%} | {counts.jaccard:.2%} |"
    )


def _classification_row(label: str, counts: Counts) -> str:
    return (
        f"| {label} | {counts.accuracy:.2%} | {counts.precision:.2%} | "
        f"{counts.recall:.2%} | {counts.f1:.2%} |"
    )


def _add_set_match(counts: Counts, gold: set, predicted: set) -> None:
    counts.tp += len(gold & predicted)
    counts.fp += len(predicted - gold)
    counts.fn += len(gold - predicted)
    counts.tn += 0


def _gold_allocations(row: dict) -> dict[tuple[str, str], float]:
    return {
        (item["ad_variant_id"], item["scope"]["scope_id"]): float(item["allocation_usd"])
        for item in json.loads(row["allocations_json"])
    }


def _plan_allocations(plan: Plan) -> dict[tuple[str, str], float]:
    return {(item.ad_variant_id, item.scope_id): float(item.allocation_usd) for item in plan.allocations}


def _gold_decision_metrics(row: dict) -> dict[tuple[str, str], dict]:
    return {
        (item["ad_variant_id"], item["scope"]["scope_id"]): item
        for item in json.loads(row["decision_metrics_json"])
    }


def _plan_decision_metrics(plan: Plan) -> dict[tuple[str, str], dict]:
    return {
        (item["ad_variant_id"], item["scope"]["scope_id"]): item
        for item in plan.decision_metrics
    }


def _creative_surface(element: str) -> str:
    text = (element or "").lower()
    if any(token in text for token in ("video", "opening", "shot", "scene", "frame")):
        return "video"
    if any(token in text for token in ("image", "photo", "still", "visual", "cup", "product")):
        return "image"
    if any(token in text for token in ("copy", "sentence", "message", "headline", "delivery", "cta")):
        return "copy"
    return "other"


def _same_number(expected, actual) -> bool:
    if expected is None and actual is None:
        return True
    if expected is None or actual is None:
        return False
    return abs(float(expected) - float(actual)) <= 0.02


def _contract_ok(plan: Plan) -> bool:
    if not plan.case_id or not plan.rationale.strip():
        return False
    for name in (
        "allocations",
        "decision_metrics",
        "creative_recommendations",
        "comparisons",
        "evidence_refs",
    ):
        if not isinstance(getattr(plan, name), list):
            return False
    if not plan.decision_metrics or not plan.evidence_refs:
        return False
    amounts = [float(item.allocation_usd) for item in plan.allocations]
    if any(not math.isfinite(amount) or amount <= 0 for amount in amounts):
        return False
    return all(isinstance(item, dict) for item in plan.decision_metrics)


def _ratio(part: float, total: float, *, empty: float = 0.0) -> float:
    return part / total if total else empty


def _mean(total: float, count: int) -> float:
    return total / count if count else 0.0
