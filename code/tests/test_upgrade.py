"""Regression coverage for the evidence/vision/experiment upgrade."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from orchestrate.agentic import AgenticDecisionAgent
from orchestrate import config as config_module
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


@pytest.mark.parametrize("directory_name", ["submission", "code"])
def test_flat_archive_defaults_paths_to_extraction_root(
    tmp_path, monkeypatch, directory_name
):
    extraction_root = tmp_path / directory_name
    package_file = extraction_root / "orchestrate" / "config.py"
    package_file.parent.mkdir(parents=True)
    (extraction_root / "dataset").mkdir()
    monkeypatch.setattr(config_module, "__file__", str(package_file))
    monkeypatch.delenv("ORCHESTRATE_DATASET_DIR", raising=False)
    monkeypatch.delenv("ORCHESTRATE_EVALUATION_DIR", raising=False)

    config = Config.load()

    assert config.repo_root == extraction_root.resolve()
    assert config.dataset_dir == extraction_root.resolve() / "dataset"
    assert config.evaluation_dir == extraction_root.resolve() / "evaluation"


def test_checkout_config_defaults_to_repository_paths(tmp_path, monkeypatch):
    checkout_root = tmp_path / "checkout"
    package_file = checkout_root / "code" / "orchestrate" / "config.py"
    package_file.parent.mkdir(parents=True)
    (checkout_root / "dataset").mkdir()
    monkeypatch.setattr(config_module, "__file__", str(package_file))
    monkeypatch.delenv("ORCHESTRATE_DATASET_DIR", raising=False)
    monkeypatch.delenv("ORCHESTRATE_EVALUATION_DIR", raising=False)

    config = Config.load()

    assert config.repo_root == checkout_root.resolve()
    assert config.dataset_dir == checkout_root.resolve() / "dataset"
    assert config.evaluation_dir == checkout_root.resolve() / "code" / "evaluation"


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


def test_result_deadline_does_not_claim_feasibility_without_delivery_duration(container):
    base = container.store.requests_by_case["case_138"]
    request = dataclasses.replace(
        base,
        question="Design a follow-up A/B test and report the settled result by December 31, 2026.",
    )
    plan = container.pipeline.run(request)
    proposed = next(
        comparison
        for comparison in plan.comparisons
        if comparison.get("status") == "proposed"
    )

    assert proposed["timing_status"] == "unknown"
    assert proposed["delivery_duration_status"] == "unknown"
    assert proposed["delivery_duration_days"] is None
    assert proposed["required_delivery_days"] is None
    assert "fits_deadline" not in proposed
    assert container.evaluator._check(request, plan).overall == "pass"


def test_media_inspection_reports_only_measured_facts(container):
    request = container.store.requests_by_case["case_71"]
    intent = container.pipeline.intent_parser.parse(request)
    bundle = container.pipeline.evidence_builder.build(request, intent)
    ad = next(ad for ad in bundle.campaign_ads if ad.media_path)
    inspector = MediaInspector(container.store)
    observation = inspector.observe(ad)
    assert isinstance(observation, CreativeObservation)
    assert observation.asset_type in ("image", "video")
    assert observation.relevant_facts or observation.limitations
    summary = inspector.summary_for(ad.media_path)
    if observation.asset_type == "video":
        has_summary_facts = (
            "width" in observation.relevant_facts
            or observation.relevant_facts.get("duration_seconds") is not None
        )
    else:
        has_summary_facts = bool(observation.relevant_facts.get("width"))
    assert bool(summary) == has_summary_facts
    if not has_summary_facts:
        assert observation.limitations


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
    arm_results = {arm["arm_id"]: arm for arm in analyzed[0]["arm_results"]}
    primary_a = arm_results[difference["arm_a"]]["primary"]["value"]
    primary_b = arm_results[difference["arm_b"]]["primary"]["value"]
    if primary_a is not None and primary_b is not None:
        assert difference["primary_effect"] == round(primary_b - primary_a, 4)
    if "primary" in difference["confidence_interval"]:
        assert difference["confidence_interval"]["primary"]["direction"] == (
            f"{difference['arm_b']} minus {difference['arm_a']}"
        )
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


def test_optimizer_marks_model_priority_as_not_globally_optimal(container):
    request = container.store.requests_by_case["case_71"]
    intent = container.pipeline.intent_parser.parse(request)
    bundle = container.pipeline.evidence_builder.build(request, intent)
    candidates = [candidate for candidate in bundle.candidates if candidate.fundable]
    lowest_efficiency = min(candidates, key=lambda candidate: candidate.efficiency)

    solution = ConstrainedAllocationOptimizer().solve(
        bundle,
        intent,
        priorities=[(lowest_efficiency.ad_id, lowest_efficiency.scope_id)],
    )

    assert solution.optimality_status == "priority_constrained"
    assert (
        solution.allocations[0].ad_variant_id,
        solution.allocations[0].scope_id,
    ) == (lowest_efficiency.ad_id, lowest_efficiency.scope_id)


def test_agentic_tool_investigation_can_change_candidate_priority(container):
    request = container.store.requests_by_case["case_36"]
    intent = container.pipeline.intent_parser.parse(request)
    bundle = container.pipeline.evidence_builder.build(request, intent)
    candidates = [candidate for candidate in bundle.candidates if candidate.fundable]
    preferred = next(candidate for candidate in candidates if candidate.ad_id == "ad_11")

    class ToolUsingModel:
        enabled = True

        def __init__(self):
            self.calls = 0

        def complete(self, system, user, json_mode=False):
            self.calls += 1
            if self.calls == 1:
                return json.dumps({
                    "action": "tool",
                    "tool": "inspect_candidate",
                    "arguments": {"ad_id": preferred.ad_id, "scope_id": preferred.scope_id},
                })
            return json.dumps({
                "action": "final",
                "priorities": [{
                    "ad_id": preferred.ad_id,
                    "scope_id": preferred.scope_id,
                    "evidence_refs": preferred.outcome_report_ids[:1],
                }],
                "deferred": [],
                "decision_summary": "Prioritize the eligible placement with confirmed evidence.",
            })

    agent = AgenticDecisionAgent(ToolUsingModel(), container.store)
    pipeline = dataclasses.replace(container.pipeline, decision_agent=agent)
    plan = pipeline.run(request)

    assert plan.trace["agentic_decision"]["mode"] == "agentic"
    assert plan.trace["agentic_decision"]["tools_used"][0]["tool"] == "inspect_candidate"
    assert preferred.outcome_report_ids[0] in plan.trace["agentic_decision"]["tools_used"][0]["source_ids"]
    assert plan.trace["agentic_decision"]["priority_evidence"] == [{
        "ad_id": preferred.ad_id,
        "scope_id": preferred.scope_id,
        "evidence_refs": preferred.outcome_report_ids[:1],
    }]
    assert plan.trace["agentic_decision"]["model_calls"] == 2
    assert plan.trace["allocation_solution"]["optimality_status"] == "priority_constrained"
    assert plan.allocations[0].ad_variant_id == preferred.ad_id
    assert plan.allocations[0].allocation_usd == request.budget_usd


def test_agentic_rejects_priority_with_cross_candidate_evidence(container):
    request = container.store.requests_by_case["case_36"]
    intent = container.pipeline.intent_parser.parse(request)
    bundle = container.pipeline.evidence_builder.build(request, intent)
    candidates = [candidate for candidate in bundle.candidates if candidate.fundable]
    assert len(candidates) >= 2
    inspected, prioritized = candidates[0], candidates[1]

    class CrossCandidateCitationModel:
        enabled = True

        def __init__(self):
            self.calls = 0

        def complete(self, system, user, json_mode=False):
            self.calls += 1
            if self.calls == 1:
                return json.dumps({
                    "action": "tool",
                    "tool": "inspect_candidate",
                    "arguments": {"ad_id": inspected.ad_id, "scope_id": inspected.scope_id},
                })
            return json.dumps({
                "action": "final",
                "priorities": [{
                    "ad_id": prioritized.ad_id,
                    "scope_id": prioritized.scope_id,
                    "evidence_refs": inspected.outcome_report_ids[:1],
                }],
                "deferred": [],
                "decision_summary": "Prioritize this placement.",
            })

    pipeline = dataclasses.replace(
        container.pipeline,
        decision_agent=AgenticDecisionAgent(CrossCandidateCitationModel(), container.store),
    )
    plan = pipeline.run(request)

    assert plan.trace["agentic_decision"]["mode"] == "local_evidence_fallback"
    assert plan.trace["agentic_decision"]["fallback_reason"] == "invalid_candidate_recommendation"
    assert plan.allocations[0].ad_variant_id == "ad_09"
    assert plan.trace["allocation_solution"]["optimality_status"] == "exact_continuous"


def test_agentic_rejects_unknown_candidate_and_uses_explicit_fallback(container):
    request = container.store.requests_by_case["case_36"]

    class InvalidModel:
        enabled = True

        def complete(self, system, user, json_mode=False):
            return json.dumps({
                "action": "final",
                "priorities": [{"ad_id": "ad_999999", "scope_id": "scope_missing"}],
                "deferred": [],
                "decision_summary": "Use the invented placement.",
            })

    pipeline = dataclasses.replace(
        container.pipeline,
        decision_agent=AgenticDecisionAgent(InvalidModel(), container.store),
    )
    plan = pipeline.run(request)

    assert plan.trace["agentic_decision"]["mode"] == "local_evidence_fallback"
    assert plan.trace["agentic_decision"]["fallback_reason"] == "invalid_candidate_recommendation"
    assert plan.allocations[0].ad_variant_id == "ad_09"


def test_agentic_rejects_uncited_deferral(container):
    request = container.store.requests_by_case["case_36"]
    intent = container.pipeline.intent_parser.parse(request)
    bundle = container.pipeline.evidence_builder.build(request, intent)
    candidate = next(item for item in bundle.candidates if item.fundable)

    class UncitedDeferralModel:
        enabled = True

        def complete(self, system, user, json_mode=False):
            return json.dumps({
                "action": "final",
                "priorities": [],
                "deferred": [{
                    "ad_id": candidate.ad_id,
                    "scope_id": candidate.scope_id,
                    "reason": "Hold this placement without checking its source evidence.",
                    "evidence_refs": candidate.outcome_report_ids[:1],
                }],
                "decision_summary": "Defer the placement for review.",
            })

    pipeline = dataclasses.replace(
        container.pipeline,
        decision_agent=AgenticDecisionAgent(UncitedDeferralModel(), container.store),
    )
    plan = pipeline.run(request)

    assert plan.trace["agentic_decision"]["mode"] == "local_evidence_fallback"
    assert plan.trace["agentic_decision"]["fallback_reason"] == "invalid_candidate_recommendation"
    assert plan.allocations[0].ad_variant_id == "ad_09"


def test_agent_deferrals_are_visible_and_not_misreported_as_cap_exhaustion(container):
    request = container.store.requests_by_case["case_36"]
    intent = container.pipeline.intent_parser.parse(request)
    bundle = container.pipeline.evidence_builder.build(request, intent)
    fundable = [candidate for candidate in bundle.candidates if candidate.fundable]
    deferred = [
        {
            "ad_id": candidate.ad_id,
            "scope_id": candidate.scope_id,
            "reason": "Insufficient confidence after reviewing the placement evidence.",
            "evidence_refs": candidate.outcome_report_ids[:1],
        }
        for candidate in fundable
    ]

    class DeferringModel:
        enabled = True

        def __init__(self):
            self.calls = 0

        def complete(self, system, user, json_mode=False):
            self.calls += 1
            if self.calls <= len(fundable):
                candidate = fundable[self.calls - 1]
                return json.dumps({
                    "action": "tool",
                    "tool": "inspect_candidate",
                    "arguments": {"ad_id": candidate.ad_id, "scope_id": candidate.scope_id},
                })
            return json.dumps({
                "action": "final",
                "priorities": [],
                "deferred": deferred,
                "decision_summary": "Hold the placements for review.",
            })

    pipeline = dataclasses.replace(
        container.pipeline,
        decision_agent=AgenticDecisionAgent(DeferringModel(), container.store),
    )
    plan = pipeline.run(request)

    assert plan.allocations == []
    assert plan.unallocated_budget_usd == request.budget_usd
    assert "agent deferred 2 otherwise-fundable placement(s)" in plan.rationale.lower()
    assert "caps are exhausted" not in plan.rationale.lower()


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
