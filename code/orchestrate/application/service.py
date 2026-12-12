"""Planning use-cases.

The service owns orchestration policy that is independent of transport:
single-plan validation, batch isolation, fallback rows, and evaluation. It
depends only on ports, so the same use-cases run from the CLI, the HTTP API,
tests, or a future queue worker.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from ..domain import Plan, Request
from ..ports import DatasetCatalog, PlanBuilder, PlanEvaluator
from .validation import RequestValidationError, validate_plan, validate_request

logger = logging.getLogger(__name__)


class UnknownCaseError(KeyError):
    """The requested case is not present in the supplied dataset."""


@dataclass(frozen=True)
class CaseView:
    """Application-level case description; transport models stay in interfaces."""

    request: Request
    brief: str


@dataclass(frozen=True)
class CaseFailure:
    case_id: str
    error_type: str
    message: str


@dataclass
class BatchResult:
    plans: list[Plan]
    failures: list[CaseFailure] = field(default_factory=list)
    requested: int = 0
    elapsed_s: float = 0.0

    @property
    def completed(self) -> int:
        return len(self.plans)

    @property
    def failed(self) -> int:
        return len(self.failures)


class PlanningService:
    """Coordinates the deterministic planner and the independent evaluator."""

    def __init__(
        self,
        builder: PlanBuilder,
        catalog: DatasetCatalog,
        evaluator: PlanEvaluator | None = None,
        max_batch: int = 500,
    ) -> None:
        self.builder = builder
        self.catalog = catalog
        self.evaluator = evaluator
        self.max_batch = max(1, int(max_batch))

    def plan(self, request: Request) -> Plan:
        validate_request(request)
        plan = self.builder.run(request)
        validate_plan(plan, request)
        return plan

    def plan_case(self, case_id: str) -> Plan:
        return self.plan(self.base_request(case_id))

    def case_ids(self) -> list[str]:
        return [request.case_id for request in self.catalog.requests]

    def scored_requests(self) -> list[Request]:
        return list(self.catalog.requests)

    def base_request(self, case_id: str) -> Request:
        key = (case_id or "").strip()
        request = self.catalog.requests_by_case.get(key)
        if request is None:
            raise UnknownCaseError(key)
        return request

    def case_view(self, case_id: str) -> CaseView:
        request = self.base_request(case_id)
        return CaseView(
            request=request,
            brief=self.catalog.brief_for(request.campaign_id),
        )

    def plan_batch(
        self,
        requests: list[Request],
        *,
        fail_fast: bool = False,
        fallback: bool = True,
    ) -> BatchResult:
        if len(requests) > self.max_batch:
            raise RequestValidationError(
                f"batch size {len(requests)} exceeds configured maximum {self.max_batch}"
            )
        started = time.perf_counter()
        plans: list[Plan] = []
        failures: list[CaseFailure] = []
        for request in requests:
            try:
                plans.append(self.plan(request))
            except Exception as exc:  # never let one case abort a scored batch
                if fail_fast:
                    raise
                failure = CaseFailure(
                    case_id=request.case_id,
                    error_type=type(exc).__name__,
                    message=str(exc) or type(exc).__name__,
                )
                failures.append(failure)
                logger.warning(
                    "plan failed",
                    extra={"case_id": request.case_id, "error_type": failure.error_type},
                )
                if fallback:
                    plans.append(self._fallback_plan(request, exc))
        return BatchResult(
            plans=plans,
            failures=failures,
            requested=len(requests),
            elapsed_s=round(time.perf_counter() - started, 3),
        )

    def evaluate(self, plans: list[Plan]):
        if self.evaluator is None:
            raise RuntimeError("an evaluator is not configured")
        return self.evaluator.evaluate({plan.case_id: plan for plan in plans})

    @staticmethod
    def _fallback_plan(request: Request, error: Exception) -> Plan:
        budget = max(0.0, float(request.budget_usd))
        return Plan(
            case_id=request.case_id,
            allocations=[],
            unallocated_budget_usd=budget,
            decision_metrics=[],
            creative_recommendations=[],
            comparisons=[],
            evidence_refs=[
                {
                    "source_id": request.case_id,
                    "detail": f"Budget ${budget:g}; cutoff {request.as_of}.",
                }
            ],
            rationale=(
                "No plan could be produced from the available evidence "
                f"({type(error).__name__}). The full budget is left unallocated."
            ),
            trace={"error": type(error).__name__},
        )

    def assert_plan(self, plan: Plan, request: Request) -> None:
        """Public guard for callers that build a plan outside :meth:`plan`."""
        validate_plan(plan, request)
