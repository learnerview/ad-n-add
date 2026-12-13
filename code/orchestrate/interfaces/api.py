"""FastAPI delivery interface.

The API is intentionally thin: it validates transport-level input, delegates to
``PlanningService``, and serialises domain plans. No business rule is
reimplemented here. Start it with::

    uvicorn orchestrate.interfaces.api:create_app --factory --port 8080
"""
from __future__ import annotations

import logging
import secrets
import time
import uuid
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from ..application.service import CaseFailure, UnknownCaseError
from ..application.validation import PlanValidationError, RequestValidationError
from ..domain import Objective, Request as DomainRequest
from ..infrastructure.container import APP_VERSION, AppContainer, build_container
from ..infrastructure.logging import configure_logging, request_id

logger = logging.getLogger(__name__)


class ScopeModel(BaseModel):
    scope_id: str


class AllocationModel(BaseModel):
    ad_variant_id: str
    scope: ScopeModel
    allocation_usd: float


class PlanInput(BaseModel):
    """Either a stored case id or a complete ad-hoc request."""

    model_config = ConfigDict(extra="forbid")

    case_id: str | None = Field(default=None, examples=["case_01"])
    campaign_id: str | None = None
    question: str | None = None
    as_of: str | None = Field(default=None, examples=["2026-12-10"])
    decision_deadline: str | None = Field(default=None, examples=["2026-12-15"])
    budget_usd: float | None = Field(default=None, ge=0)
    objective: Literal["cost_per_outcome", "max_confirmed_outcomes", "net_value"] | None = None
    success_event: str | None = None
    outcome_value_usd: float | None = None
    incentive_cost_usd: float | None = None
    secondary_metric: str | None = None
    secondary_operator: Literal["<=", ">="] | None = None
    secondary_limit_pct: float | None = None

    def to_request(self, base: DomainRequest) -> DomainRequest:
        """Apply optional what-if overrides to a stored evidence case.

        A request id is required because it is the key to the campaign, scopes,
        and reports. Scenario planning can still change the question, cutoff,
        budget, objective, or limits without changing the underlying evidence.
        """
        if self.case_id is None:
            raise RequestValidationError(
                "case_id is required; an ad-hoc request needs a stored evidence context"
            )
        return DomainRequest(
            case_id=base.case_id,
            campaign_id=self.campaign_id or base.campaign_id,
            question=self.question or base.question,
            as_of=self.as_of or base.as_of,
            decision_deadline=self.decision_deadline or base.decision_deadline,
            budget_usd=float(base.budget_usd if self.budget_usd is None else self.budget_usd),
            objective=Objective.parse(self.objective) if self.objective else base.objective,
            success_event=self.success_event or base.success_event,
            outcome_value_usd=(
                base.outcome_value_usd
                if self.outcome_value_usd is None
                else self.outcome_value_usd
            ),
            incentive_cost_usd=(
                base.incentive_cost_usd
                if self.incentive_cost_usd is None
                else self.incentive_cost_usd
            ),
            secondary_metric=self.secondary_metric or base.secondary_metric,
            secondary_operator=self.secondary_operator or base.secondary_operator,
            secondary_limit_pct=float(
                base.secondary_limit_pct
                if self.secondary_limit_pct is None
                else self.secondary_limit_pct
            ),
        )


class BatchPlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_ids: list[str] = Field(min_length=1, max_length=500)


class PlanResponse(BaseModel):
    case_id: str
    allocations: list[AllocationModel]
    unallocated_budget_usd: float
    decision_metrics: list[dict[str, Any]]
    creative_recommendations: list[dict[str, Any]]
    comparisons: list[dict[str, Any]]
    evidence_refs: list[dict[str, Any]]
    rationale: str
    intent: dict[str, Any] = Field(default_factory=dict)
    trace: dict[str, Any] = Field(default_factory=dict)


class PlanError(BaseModel):
    case_id: str
    error_type: str
    message: str


class BatchPlanResponse(BaseModel):
    requested: int
    completed: int
    failed: int
    plans: list[PlanResponse]
    errors: list[PlanError]


class CaseResponse(BaseModel):
    case_id: str
    campaign_id: str
    objective: str
    as_of: str
    decision_deadline: str
    budget_usd: float
    success_event: str
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float
    question: str
    brief: str


def _amount(value: float):
    rounded = round(float(value), 2)
    return int(rounded) if abs(rounded - round(rounded)) < 1e-9 else rounded


def _plan_response(plan) -> PlanResponse:
    return PlanResponse(
        case_id=plan.case_id,
        allocations=[
            {
                "ad_variant_id": allocation.ad_variant_id,
                "scope": {"scope_id": allocation.scope_id},
                "allocation_usd": _amount(allocation.allocation_usd),
            }
            for allocation in plan.allocations
        ],
        unallocated_budget_usd=_amount(plan.unallocated_budget_usd),
        decision_metrics=plan.decision_metrics,
        creative_recommendations=plan.creative_recommendations,
        comparisons=plan.comparisons,
        evidence_refs=plan.evidence_refs,
        rationale=plan.rationale,
        intent=plan.intent,
        trace=plan.trace,
    )


def _error(failure: CaseFailure) -> PlanError:
    return PlanError(
        case_id=failure.case_id,
        error_type=failure.error_type,
        message=failure.message,
    )


def create_app(container: AppContainer | None = None) -> FastAPI:
    app_container = container or build_container()
    cfg = app_container.config
    configure_logging(cfg.log_level, cfg.json_logs)

    app = FastAPI(
        title="Orchestrate Campaign Planning API",
        version=APP_VERSION,
        description=(
            "Agentic campaign planning with bounded evidence tools and independent "
            "budget, eligibility, and metric validation."
        ),
    )
    app.state.container = app_container

    def authorize(authorization: str | None = Header(default=None)) -> None:
        expected = cfg.service_token
        supplied = ""
        if authorization and authorization.lower().startswith("bearer "):
            supplied = authorization[7:].strip()
        if expected:
            if not supplied or not secrets.compare_digest(supplied, expected):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="missing or invalid bearer token",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            return
        if cfg.require_auth:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "authentication is required but ORCHESTRATE_SERVICE_TOKEN is not "
                    "configured; set a token or set ORCHESTRATE_REQUIRE_AUTH=false for "
                    "local-only use"
                ),
            )

    @app.middleware("http")
    async def request_context(request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        token = request_id.set(rid)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            response.headers["x-request-id"] = rid
            logger.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
            return response
        finally:
            request_id.reset(token)

    @app.exception_handler(UnknownCaseError)
    async def unknown_case(_request, exc: UnknownCaseError):
        return JSONResponse(
            status_code=404,
            content={"detail": f"unknown case_id: {exc.args[0] if exc.args else ''}"},
        )

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(PlanValidationError)
    async def invalid_request(_request, exc: Exception):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(Exception)
    async def unhandled(_request, exc: Exception):
        logger.exception("unhandled request error")
        return JSONResponse(
            status_code=500,
            content={"detail": "internal server error", "request_id": request_id.get()},
        )

    @app.get("/", include_in_schema=False)
    def root():
        return {
            "service": "orchestrate-campaign-planning",
            "version": APP_VERSION,
            "docs": "/docs",
            "health": "/healthz",
        }

    @app.get("/healthz", tags=["operations"])
    def health():
        return {"status": "ok", "version": APP_VERSION}

    @app.get("/readyz", tags=["operations"])
    def ready():
        report = app_container.readiness
        if not report["ready"]:
            return JSONResponse(status_code=503, content=report)
        return {
            "status": "ready",
            "version": APP_VERSION,
            "dataset": report,
            "counts": app_container.counts(),
        }

    @app.get("/v1/meta", tags=["operations"])
    def meta(_: None = Depends(authorize)):
        return {
            "version": APP_VERSION,
            "started_at": app_container.started_at,
            "llm_enabled": bool(getattr(app_container.llm, "enabled", False)),
            "llm_tool_calling": bool(getattr(app_container.llm, "supports_tool_calling", False)),
            "planner_mode": (
                "agentic_with_guardrails"
                if bool(getattr(app_container.llm, "enabled", False))
                else "local_evidence_fallback"
            ),
            "decision_agent": "bounded_read_only_tools",
            "auth_required": bool(cfg.service_token) or cfg.require_auth,
            "dataset_fingerprint": app_container.readiness["fingerprint"],
            "counts": app_container.counts(),
            "limits": {"max_batch": cfg.max_batch},
        }

    @app.get("/v1/cases", tags=["cases"])
    def cases(_: None = Depends(authorize)):
        case_ids = app_container.service.case_ids()
        return {"count": len(case_ids), "case_ids": case_ids}

    @app.get("/v1/cases/{case_id}", response_model=CaseResponse, tags=["cases"])
    def case(case_id: str, _: None = Depends(authorize)):
        view = app_container.service.case_view(case_id)
        request = view.request
        return CaseResponse(
            case_id=request.case_id,
            campaign_id=request.campaign_id,
            objective=request.objective.value,
            as_of=request.as_of,
            decision_deadline=request.decision_deadline,
            budget_usd=request.budget_usd,
            success_event=request.success_event,
            secondary_metric=request.secondary_metric,
            secondary_operator=request.secondary_operator,
            secondary_limit_pct=request.secondary_limit_pct,
            question=request.question,
            brief=view.brief,
        )

    @app.post("/v1/plans", response_model=PlanResponse, tags=["planning"])
    def create_plan(payload: PlanInput, _: None = Depends(authorize)):
        case_id = (payload.case_id or "").strip()
        if not case_id:
            raise RequestValidationError(
                "case_id is required; an ad-hoc request needs a stored evidence context"
            )
        base = app_container.service.base_request(case_id)
        request = payload.to_request(base)
        plan = app_container.service.plan(request)
        return _plan_response(plan)

    @app.post("/v1/plans/batch", response_model=BatchPlanResponse, tags=["planning"])
    def create_plans(payload: BatchPlanInput, _: None = Depends(authorize)):
        found: list[DomainRequest] = []
        errors: list[CaseFailure] = []
        for case_id in payload.case_ids:
            try:
                found.append(app_container.service.base_request(case_id))
            except UnknownCaseError:
                errors.append(CaseFailure(case_id, "UnknownCaseError", "unknown case_id"))
        result = app_container.service.plan_batch(found, fallback=False)
        errors.extend(result.failures)
        return BatchPlanResponse(
            requested=len(payload.case_ids),
            completed=result.completed,
            failed=len(errors),
            plans=[_plan_response(plan) for plan in result.plans],
            errors=[_error(failure) for failure in errors],
        )

    return app
