"""Regression coverage for the evidence/vision/experiment upgrade."""
from __future__ import annotations

from pathlib import Path

import pytest

from orchestrate.config import Config
from orchestrate.contracts import CreativeObservation, ValidationResult
from orchestrate.critic import DecisionCritic
from orchestrate.experiment import ExperimentAnalyzer
from orchestrate.infrastructure.container import build_container
from orchestrate.intent import IntentParser
from orchestrate.media import media_label, media_paths, media_surface
from orchestrate.media_inspection import MediaInspector
from orchestrate.optimizer import ConstrainedAllocationOptimizer
from orchestrate.repositories import DataStore

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def container():
    return build_container(Config.load(ROOT), enable_llm=False)


def test_media_helpers_cover_secondary_asset_formats():
    value = "images/a.PNG\nvideo/b.webm\nimages/c.webp"
    assert len(media_paths(value)) == 3
    assert media_surface("video/b.webm") == "video"
    assert media_label(value) == "video and image"


def test_intent_parses_fee_deadline_and_proposal_without_arithmetic_model(container):
    case = container.store.requests_by_case["case_153"]
    intent = IntentParser().parse(case)
    assert intent.one_time_fee_usd is not None
    assert intent.per_arm_usd is not None
    assert intent.needs_proposal is True
    deadline_intent = IntentParser().parse(container.store.requests_by_case["case_138"])
    assert deadline_intent.test_deadline
    assert deadline_intent.test_deadline_kind == "result"


def test_media_inspection_reports_only_measured_facts(container):
    request = container.store.requests_by_case["case_71"]
    intent = container.pipeline.intent_parser.parse(request)
    bundle = container.pipeline.evidence_builder.build(request, intent)
    ad = next(ad for ad in bundle.campaign_ads if ad.media_path)
    inspector = MediaInspector(container.store)
    observation = inspector.observe(ad)
    assert isinstance(observation, CreativeObservation)
    assert observation.asset_type in ("image", "video")
    assert any("not inferred" in item.lower() or "limited" in item.lower() for item in observation.limitations) or observation.relevant_facts
    assert inspector.summary_for(ad.media_path)


def test_completed_experiment_difference_is_reconstructed_from_source(container):
    request = container.store.requests_by_case["case_71"]
    intent = container.pipeline.intent_parser.parse(request)
    bundle = container.pipeline.evidence_builder.build(request, intent)
    allocations, unallocated = container.pipeline.allocation_policy.select(request, intent).allocate(bundle, intent)
    creative = container.pipeline.creative_builder.build(bundle, intent, allocations)
    comparisons = container.pipeline.comparison_builder.build(bundle, intent, allocations, unallocated, creative)
    analyzed = [comp for comp in comparisons if comp.get("status") == "analyzed"]
    assert analyzed
    difference = analyzed[0]["experiment_difference"]
    assert difference["arm_a"] != difference["arm_b"]
    assert difference["randomization_status"] in ("randomized", "compromised", "unknown")
    assert "significant" not in str(difference["practical_significance"]).lower()
    assert difference["limitations"]


def test_optimizer_respects_budget_and_caps(container):
    request = container.store.requests_by_case["case_71"]
    intent = container.pipeline.intent_parser.parse(request)
    bundle = container.pipeline.evidence_builder.build(request, intent)
    solution = ConstrainedAllocationOptimizer().solve(bundle, intent)
    total = sum(allocation.allocation_usd for allocation in solution.allocations)
    assert abs(total + solution.unallocated_usd - request.budget_usd) <= 0.011
    for allocation in solution.allocations:
        candidate = bundle.candidate_index()[(allocation.ad_variant_id, allocation.scope_id)]
        if candidate.cap_usd is not None:
            assert allocation.allocation_usd <= candidate.cap_usd + 0.011
    assert solution.optimality_status == "exact_continuous"


def test_critic_accepts_a_fully_grounded_plan(container):
    plan = container.service.plan_case("case_71")
    intent = container.pipeline.intent_parser.parse(container.service.base_request("case_71"))
    bundle = container.pipeline.evidence_builder.build(container.service.base_request("case_71"), intent)
    critique = DecisionCritic(bundle).review(
        plan.allocations,
        plan.unallocated_budget_usd,
        plan.decision_metrics,
        plan.comparisons,
        plan.creative_recommendations,
        plan.evidence_refs,
    )
    assert isinstance(critique, ValidationResult)
    assert critique.issues == []
    assert "execution" in plan.trace
    assert plan.trace["execution"]["case_id"] == "case_71"
