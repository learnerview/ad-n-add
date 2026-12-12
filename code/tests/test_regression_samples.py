"""Regression lock: the agent must reproduce every worked sample plan.

These assertions are the strongest signal that the evidence, metric, and
allocation policy generalises, because the 37 sample plans are the only ground
truth supplied with the challenge.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from orchestrate.config import Config
from orchestrate.io_utils import read_requests
from orchestrate.pipeline import AgentPipeline
from orchestrate.repositories import DataStore

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def context():
    cfg = Config.load(ROOT)
    store = DataStore(cfg)
    pipeline = AgentPipeline(store, llm=None)
    requests = read_requests(cfg.dataset_dir / "sample_marketing_requests.csv")
    with open(cfg.dataset_dir / "sample_output.csv", newline="", encoding="utf-8-sig") as fh:
        gold = {row["case_id"]: row for row in csv.DictReader(fh)}
    plans = {r.case_id: pipeline.run(r) for r in requests}
    return plans, gold


def _gold_alloc(row):
    return sorted(
        (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
        for a in json.loads(row["allocations_json"])
    )


def _pred_alloc(plan):
    return sorted((a.ad_variant_id, a.scope_id, round(a.allocation_usd, 2)) for a in plan.allocations)


def test_allocations_match_all_samples(context):
    plans, gold = context
    failures = []
    for case_id, row in gold.items():
        if _gold_alloc(row) != _pred_alloc(plans[case_id]):
            failures.append((case_id, _gold_alloc(row), _pred_alloc(plans[case_id])))
    assert not failures, failures


def test_unallocated_budget_matches_all_samples(context):
    plans, gold = context
    failures = []
    for case_id, row in gold.items():
        expected = round(float(row["unallocated_budget_usd"]), 2)
        actual = round(plans[case_id].unallocated_budget_usd, 2)
        if abs(expected - actual) > 0.011:
            failures.append((case_id, expected, actual))
    assert not failures, failures


def test_decision_metric_keys_and_values_match(context):
    plans, gold = context
    failures = []
    for case_id, row in gold.items():
        expected = {
            (m["ad_variant_id"], m["scope"]["scope_id"]): m
            for m in json.loads(row["decision_metrics_json"])
        }
        actual = {(m["ad_variant_id"], m["scope"]["scope_id"]): m for m in plans[case_id].decision_metrics}
        if set(expected) != set(actual):
            failures.append((case_id, "keys", sorted(set(expected) - set(actual)), sorted(set(actual) - set(expected))))
            continue
        for key, exp in expected.items():
            got = actual[key]
            if exp["primary"]["status"] != got["primary"]["status"]:
                failures.append((case_id, key, "primary status", exp["primary"], got["primary"]))
            if not _close(exp["primary"].get("value"), got["primary"].get("value")):
                failures.append((case_id, key, "primary value", exp["primary"], got["primary"]))
            es = exp.get("secondary") or {}
            gs = got.get("secondary") or {}
            if es.get("status") != gs.get("status"):
                failures.append((case_id, key, "secondary status", es, gs))
            if not _close(es.get("value"), gs.get("value")):
                failures.append((case_id, key, "secondary value", es, gs))
            if es.get("meets_limit") != gs.get("meets_limit"):
                failures.append((case_id, key, "meets_limit", es, gs))
    assert not failures, failures[:10]


def test_every_sample_has_evidence_refs(context):
    plans, _ = context
    for plan in plans.values():
        assert plan.evidence_refs, plan.case_id
        assert plan.rationale.strip(), plan.case_id


def test_creative_presence_matches_sample(context):
    plans, gold = context
    for case_id, row in gold.items():
        expected = bool(json.loads(row["creative_recommendations_json"]))
        assert bool(plans[case_id].creative_recommendations) == expected, case_id


def test_comparison_status_shape_matches_sample(context):
    plans, gold = context
    for case_id, row in gold.items():
        expected = json.loads(row["comparisons_json"])
        actual = plans[case_id].comparisons
        assert [c["status"] for c in actual] == [c["status"] for c in expected], case_id
        for exp, got in zip(expected, actual):
            if exp["status"] == "analyzed":
                assert got["comparison_id"] == exp["comparison_id"], case_id
                assert len(got["arms"]) >= 2, case_id
            else:
                for key in ("estimated_cost_usd", "available_for_test_usd", "fits_budget"):
                    if key in exp:
                        assert key in got, (case_id, key)
                        assert abs(float(got[key]) - float(exp[key])) < 0.011, (case_id, key)
                    else:
                        assert key not in got, (case_id, key)


def _close(a, b) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= 0.011
