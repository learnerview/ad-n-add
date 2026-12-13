"""Application ports.

The application and domain services talk to these small interfaces instead of
concrete SQLite, HTTP, filesystem, or provider classes. Concrete adapters live
in ``orchestrate.repositories``, ``orchestrate.llm`` and
``orchestrate.infrastructure``. Keeping the contracts here makes the planning
service testable and prevents framework details from leaking into the core.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .domain import (
    ABTestRow,
    Ad,
    AdLimitRow,
    Allocation,
    Delivery,
    EvidenceBundle,
    OutcomeRow,
    Plan,
    Request,
    Scope,
    SecondaryRow,
    VideoSegmentRow,
)
from .contracts import AgentAdvice
from .intent import Intent


@runtime_checkable
class EvidenceCatalog(Protocol):
    """Read-only snapshot used by evidence, metric, and evaluator services."""

    requests: list[Request]
    requests_by_case: dict[str, Request]
    sample_case_ids: set[str]

    def scopes_for(self, case_id: str) -> list[Scope]: ...
    def campaign_ad_list(self, campaign_id: str) -> list[Ad]: ...
    def peer_ad_list(self, campaign_id: str) -> list[Ad]: ...
    def deliveries_for(self, scope_id: str, ad_id: str) -> list[Delivery]: ...
    def deliveries_for_ad(self, ad_id: str) -> list[Delivery]: ...
    def delivery_for(self, delivery_id: str) -> Delivery | None: ...
    def ad_for(self, ad_id: str) -> Ad | None: ...
    def outcomes_for(self, delivery_id: str) -> list[OutcomeRow]: ...
    def secondary_for(self, delivery_id: str) -> list[SecondaryRow]: ...
    def limits_for(self, scope_id: str, ad_id: str) -> list[AdLimitRow]: ...
    def segments_for(self, delivery_id: str) -> list[VideoSegmentRow]: ...
    def ab_for(self, case_id: str) -> list[ABTestRow]: ...
    def brief_for(self, campaign_id: str) -> str: ...
    def media_path(self, relative_path: str) -> Path: ...


# Backwards-compatible name used by the application service.
DatasetCatalog = EvidenceCatalog


@runtime_checkable
class PlanBuilder(Protocol):
    """Turns one request into a complete, evidence-grounded plan."""

    def run(self, request: Request) -> Plan: ...


@runtime_checkable
class PlanEvaluator(Protocol):
    """Independent verifier for a batch of plans."""

    def evaluate(self, plans_by_case: dict[str, Plan] | list[Plan]) -> list[Any]: ...
    def write_report(self, verdicts: list[Any], path: Any) -> None: ...


@runtime_checkable
class IntentParserPort(Protocol):
    def parse(self, request: Request) -> Intent: ...


@runtime_checkable
class EvidenceBuilderPort(Protocol):
    def build(self, request: Request, intent: Intent) -> EvidenceBundle: ...


@runtime_checkable
class AllocationStrategy(Protocol):
    """Budget allocation policy."""

    def solve(
        self,
        bundle: EvidenceBundle,
        intent: Intent,
        priorities: list[tuple[str, str]] | None = None,
        deferred: set[tuple[str, str]] | None = None,
    ) -> "AllocationResult": ...

    def allocate(
        self,
        bundle: EvidenceBundle,
        intent: Intent,
        priorities: list[tuple[str, str]] | None = None,
        deferred: set[tuple[str, str]] | None = None,
    ) -> tuple[list[Allocation], float]: ...


@runtime_checkable
class AllocationResult(Protocol):
    allocations: list[Allocation]
    unallocated_usd: float
    optimality_status: str

    def to_dict(self) -> dict[str, Any]: ...


@runtime_checkable
class AllocationPolicy(Protocol):
    """Chooses an allocation strategy for a request."""

    def select(self, request: Request, intent: Intent) -> AllocationStrategy: ...


@runtime_checkable
class CreativeBuilderPort(Protocol):
    def build(
        self,
        bundle: EvidenceBundle,
        intent: Intent,
        allocations: list[Allocation],
    ) -> list[dict]: ...


@runtime_checkable
class ComparisonBuilderPort(Protocol):
    def build(
        self,
        bundle: EvidenceBundle,
        intent: Intent,
        allocations: list[Allocation],
        unallocated: float,
        creative: list[dict],
    ) -> list[dict]: ...


@runtime_checkable
class EvidenceRefBuilderPort(Protocol):
    def build(
        self,
        bundle: EvidenceBundle,
        allocations: list[Allocation],
        comparisons: list[dict],
        creative: list[dict],
    ) -> list[dict]: ...


@runtime_checkable
class DecisionAgentPort(Protocol):
    """Uses bounded read-only tools to prioritize evidence-backed candidates."""

    def advise(self, request: Request, bundle: EvidenceBundle, intent: Intent) -> AgentAdvice: ...


@runtime_checkable
class ModelGateway(Protocol):
    """Optional text/vision model boundary; all failures must degrade safely."""

    enabled: bool

    def complete(self, system: str, user: str, json_mode: bool = False) -> str | None: ...
    def describe_image(self, path: Any, question: str) -> str | None: ...
