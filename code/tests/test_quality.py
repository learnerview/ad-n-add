"""Quality-report tests against the worked sample plans."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestrate import quality
from orchestrate.config import Config
from orchestrate.domain import Allocation, Plan
from orchestrate.infrastructure.container import build_container
from orchestrate.io_utils import read_requests

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def sample_quality():
    cfg = Config.load(ROOT)
    container = build_container(cfg, enable_llm=False)
    requests = read_requests(cfg.dataset_dir / "sample_marketing_requests.csv")
    plans = {
        plan.case_id: plan
        for plan in container.service.plan_batch(requests, fallback=False).plans
    }
    gold = quality.read_gold(cfg.dataset_dir / "sample_output.csv")
    universe = {
        request.case_id: {
            (candidate.ad_id, candidate.scope_id)
            for candidate in container.pipeline.evidence_builder.build(
                request,
                container.pipeline.intent_parser.parse(request),
            ).candidates
        }
        for request in requests
    }
    report = quality.compare_to_gold(plans, gold, candidate_universe=universe)
    report.full_run = quality.summarize_plans(plans, requests)
    return report


def test_sample_allocation_and_decision_metrics_are_exact(sample_quality):
    assert sample_quality.allocation.f1 == 1.0
    assert sample_quality.allocation_classification.accuracy == 1.0
    assert sample_quality.allocation_exact_cases == sample_quality.gold_cases
    assert sample_quality.amount_mae == 0.0
    assert sample_quality.decision_keys.f1 == 1.0
    assert sample_quality.primary_status.value == 1.0
    assert sample_quality.primary_value.value == 1.0
    assert sample_quality.secondary_status.value == 1.0
    assert sample_quality.secondary_value.value == 1.0
    assert sample_quality.meets_limit.value == 1.0


def test_sample_budget_and_comparison_contract_are_exact(sample_quality):
    assert sample_quality.unallocated_exact_rate == 1.0
    assert sample_quality.reconciliation_rate == 1.0
    assert sample_quality.comparison_ids.f1 == 1.0
    assert sample_quality.comparison_status_rate == 1.0
    assert sample_quality.proposed_count_rate == 1.0


def test_sample_creative_targets_and_evidence_grounding(sample_quality):
    assert sample_quality.creative_presence_rate == 1.0
    assert sample_quality.creative_ads.f1 == 1.0
    assert sample_quality.creative_surfaces.f1 == 1.0
    assert sample_quality.creative_elements.f1 == 1.0
    assert sample_quality.evidence_sources.precision >= 0.99
    assert sample_quality.evidence_sources.recall >= 0.85
    assert sample_quality.evidence_sources.f1 >= 0.92


def test_quality_report_is_written(sample_quality, tmp_path):
    path = tmp_path / "quality_metrics.md"
    quality.write_report(sample_quality, path, run_summary=sample_quality.full_run)
    text = path.read_text(encoding="utf-8")
    assert "micro-F1 over funded" in text
    assert "not a holdout" in text
    assert "Funded vs unfunded candidate placement" in text
    assert "Independent evaluator" not in text


def test_classification_uses_actual_candidate_universe():
    metric = {
        "ad_variant_id": "ad_1",
        "scope": {"scope_id": "scope_1"},
        "primary": {"status": "confirmed", "value": 1.0},
        "secondary": {"status": "confirmed", "value": 1.0, "meets_limit": True},
    }
    plan = Plan(
        case_id="case_x",
        allocations=[Allocation("ad_1", "scope_1", 10.0)],
        unallocated_budget_usd=90.0,
        decision_metrics=[
            metric,
            {**metric, "ad_variant_id": "ad_2", "scope": {"scope_id": "scope_2"}},
        ],
        creative_recommendations=[],
        comparisons=[],
        evidence_refs=[{"source_id": "case_x", "detail": "context"}],
        rationale="Fund ad_1 in scope_1.",
    )
    gold = {
        "case_x": {
            "case_id": "case_x",
            "allocations_json": json.dumps(
                [{"ad_variant_id": "ad_1", "scope": {"scope_id": "scope_1"}, "allocation_usd": 10}]
            ),
            "unallocated_budget_usd": "90",
            "decision_metrics_json": json.dumps([metric]),
            "creative_recommendations_json": "[]",
            "comparisons_json": "[]",
            "evidence_refs_json": "[]",
        }
    }
    universe = {
        "case_x": {
            ("ad_1", "scope_1"),
            ("ad_2", "scope_2"),
            ("ad_3", "scope_3"),
        }
    }
    report = quality.compare_to_gold({"case_x": plan}, gold, candidate_universe=universe)
    assert report.allocation_classification.tn == 2
    assert report.allocation_classification.tp == 1
    assert report.allocation_classification.fp == 0
