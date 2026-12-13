"""Composition root.

This is the only place that knows every concrete adapter. The CLI and HTTP
interface receive a ready ``AppContainer`` and never construct a DataStore,
provider client, or pipeline themselves.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from ..allocator import DefaultAllocationPolicy
from ..agentic import AgenticDecisionAgent
from ..application.service import PlanningService
from ..comparisons import ComparisonBuilder
from ..config import Config
from ..creative import CreativeBuilder
from ..evaluator import Evaluator
from ..evidence import EvidenceBuilder
from ..intent import IntentParser
from ..llm import LLMClient
from ..metrics import MetricEngine
from ..pipeline import AgentPipeline
from ..refs import EvidenceRefBuilder
from ..repositories import DataStore
from ..usage import TokenTracker
from .dataset import readiness

APP_VERSION = "1.1.0"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AppContainer:
    config: Config
    store: DataStore
    tracker: TokenTracker
    llm: LLMClient | None
    pipeline: AgentPipeline
    evaluator: Evaluator
    service: PlanningService
    readiness: dict
    started_at: str

    @property
    def version(self) -> str:
        return APP_VERSION

    def counts(self) -> dict:
        return {
            "scored_requests": len(self.store.requests),
            "sample_requests": len(self.store.sample_case_ids),
            "scopes": len(self.store.scope_by_id),
            "ads": len(self.store.ad_by_id),
            "deliveries": len(self.store.delivery_by_id),
            "comparisons": len({row.comparison_id for row in self.store.ab_rows}),
        }


def build_container(config: Config | None = None, *, enable_llm: bool = True) -> AppContainer:
    cfg = config or Config.load()
    report = readiness(cfg.dataset_dir)
    if not report["ready"]:
        raise RuntimeError(
            "dataset is incomplete: " + ", ".join(report["missing"])
        )
    store = DataStore(cfg)
    tracker = TokenTracker()
    llm = LLMClient(cfg.llm, tracker) if enable_llm else None
    metrics = MetricEngine(store)
    pipeline = AgentPipeline(
        intent_parser=IntentParser(),
        evidence_builder=EvidenceBuilder(store, metrics),
        allocation_policy=DefaultAllocationPolicy(),
        creative_builder=CreativeBuilder(store, llm),
        comparison_builder=ComparisonBuilder(store, metrics),
        ref_builder=EvidenceRefBuilder(store),
        decision_agent=AgenticDecisionAgent(llm, store),
        model_enabled=bool(getattr(llm, "enabled", False)),
    )
    evaluator = Evaluator(store)
    service = PlanningService(
        builder=pipeline,
        catalog=store,
        evaluator=evaluator,
        max_batch=cfg.max_batch,
    )
    container = AppContainer(
        config=cfg,
        store=store,
        tracker=tracker,
        llm=llm,
        pipeline=pipeline,
        evaluator=evaluator,
        service=service,
        readiness=report,
        started_at=datetime.now(timezone.utc).isoformat(),
    )
    logger.info(
        "container ready",
        extra={"event": "startup", "case_id": None},
    )
    return container
