"""Request and plan invariants.

These checks are deliberately independent of the HTTP layer. The CLI, API and
tests all get the same guardrails, and the evaluator remains a second,
independent check of the same business rules.
"""
from __future__ import annotations

import math
from collections.abc import Iterable

from ..domain import Plan, Request, Status
from ..temporal import parse_date

EPS = 0.011
_VALID_STATUSES = {s.value for s in Status}


class RequestValidationError(ValueError):
    """The caller supplied a request that cannot be planned safely."""


class PlanValidationError(ValueError):
    """The engine produced a plan that violates the output contract."""


def validate_request(request: Request) -> None:
    if not request.case_id or not request.case_id.strip():
        raise RequestValidationError("case_id is required")
    if not request.campaign_id or not request.campaign_id.strip():
        raise RequestValidationError("campaign_id is required")
    if not request.as_of or not request.as_of.strip():
        raise RequestValidationError("as_of is required")
    if not request.decision_deadline or not request.decision_deadline.strip():
        raise RequestValidationError("decision_deadline is required")
    if parse_date(request.as_of) is None:
        raise RequestValidationError("as_of must be an ISO date")
    if parse_date(request.decision_deadline) is None:
        raise RequestValidationError("decision_deadline must be an ISO date")
    if not math.isfinite(float(request.budget_usd)) or request.budget_usd < 0:
        raise RequestValidationError("budget_usd must be a finite non-negative number")
    if request.secondary_operator not in ("<=", ">="):
        raise RequestValidationError("secondary_operator must be <= or >=")
    if not math.isfinite(float(request.secondary_limit_pct)):
        raise RequestValidationError("secondary_limit_pct must be finite")
    if not request.secondary_metric or not request.secondary_metric.strip():
        raise RequestValidationError("secondary_metric is required")
    if not request.success_event or not request.success_event.strip():
        raise RequestValidationError("success_event is required")


def validate_plan(plan: Plan, request: Request) -> None:
    if plan.case_id != request.case_id:
        raise PlanValidationError("plan case_id does not match the request")
    for name in (
        "allocations",
        "decision_metrics",
        "creative_recommendations",
        "comparisons",
        "evidence_refs",
    ):
        if not isinstance(getattr(plan, name), list):
            raise PlanValidationError(f"{name} must be a list")

    total = 0.0
    for allocation in plan.allocations:
        amount = float(allocation.allocation_usd)
        if not math.isfinite(amount) or amount <= 0:
            raise PlanValidationError("allocations must be positive and finite")
        total += amount
    unallocated = float(plan.unallocated_budget_usd)
    if not math.isfinite(unallocated) or unallocated < -EPS:
        raise PlanValidationError("unallocated_budget_usd must be non-negative")
    if abs(total + unallocated - float(request.budget_usd)) > EPS:
        raise PlanValidationError("allocations and unallocated budget must reconcile")

    if not plan.decision_metrics:
        raise PlanValidationError("decision_metrics cannot be empty")
    for metric in plan.decision_metrics:
        if not isinstance(metric, dict) or not metric.get("primary"):
            raise PlanValidationError("every decision metric needs a primary metric")
        primary = metric["primary"]
        if primary.get("status") not in _VALID_STATUSES:
            raise PlanValidationError("invalid primary status")
        secondary = metric.get("secondary")
        if secondary is not None and secondary.get("status") not in _VALID_STATUSES:
            raise PlanValidationError("invalid secondary status")

    if not plan.evidence_refs:
        raise PlanValidationError("evidence_refs cannot be empty")
    for ref in plan.evidence_refs:
        if not isinstance(ref, dict) or not ref.get("source_id") or not ref.get("detail"):
            raise PlanValidationError("every evidence reference needs source_id and detail")

    for comparison in plan.comparisons:
        if comparison.get("status") not in ("analyzed", "proposed"):
            raise PlanValidationError("comparison status must be analyzed or proposed")
        if comparison.get("status") == "analyzed" and not comparison.get("comparison_id"):
            raise PlanValidationError("analyzed comparison needs comparison_id")
        if comparison.get("status") == "proposed" and not comparison.get("decision_rule"):
            raise PlanValidationError("proposed comparison needs a decision_rule")

    if not plan.rationale or not plan.rationale.strip():
        raise PlanValidationError("rationale cannot be empty")


def validate_batch(plans: Iterable[Plan], requests: list[Request]) -> None:
    by_id = {plan.case_id: plan for plan in plans}
    for request in requests:
        plan = by_id.get(request.case_id)
        if plan is None:
            raise PlanValidationError(f"missing plan for {request.case_id}")
        validate_plan(plan, request)
