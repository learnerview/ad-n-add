"""Application ports.

The application layer talks to these small interfaces instead of concrete
SQLite, HTTP, or provider classes. The concrete adapters live in
``orchestrate.repositories``, ``orchestrate.llm`` and
``orchestrate.infrastructure``. Keeping the contracts here makes the planning
service testable and prevents framework details from leaking into the core.
"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from .domain import EvidenceBundle, Plan, Request


@runtime_checkable
class DatasetCatalog(Protocol):
    """Read-only evidence catalog used by the application service."""

    requests: list[Request]
    requests_by_case: dict[str, Request]

    def scopes_for(self, case_id: str) -> list[Any]: ...
    def campaign_ad_list(self, campaign_id: str) -> list[Any]: ...
    def brief_for(self, campaign_id: str) -> str: ...


@runtime_checkable
class PlanBuilder(Protocol):
    """Turns one request into a complete, evidence-grounded plan."""

    def run(self, request: Request) -> Plan: ...


@runtime_checkable
class PlanEvaluator(Protocol):
    """Independent verifier for a batch of plans."""

    def evaluate(self, plans_by_case: dict[str, Plan]) -> list[Any]: ...
    def write_report(self, verdicts: list[Any], path: Any) -> None: ...


@runtime_checkable
class AllocationStrategy(Protocol):
    """Budget allocation policy."""

    def allocate(self, bundle: EvidenceBundle, intent: Any) -> tuple[list[Any], float]: ...


@runtime_checkable
class ModelGateway(Protocol):
    """Optional text/vision model boundary; all failures must degrade safely."""

    enabled: bool

    def complete(self, system: str, user: str, json_mode: bool = False) -> str | None: ...
    def describe_image(self, path: Any, question: str) -> str | None: ...
