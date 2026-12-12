"""Quality-report tests against the worked sample plans."""
from __future__ import annotations

from pathlib import Path

import pytest

from orchestrate import quality
from orchestrate.config import Config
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
    report = quality.compare_to_gold(plans, gold)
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
    assert "Funded vs unfunded candidate placement" in text
    assert "Independent evaluator" not in text
