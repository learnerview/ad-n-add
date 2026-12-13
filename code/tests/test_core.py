"""Business-rule tests for the allocator, temporal cutoffs, and limits."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestrate.allocator import DefaultAllocationPolicy
from orchestrate.config import Config
from orchestrate.creative import CreativeBuilder
from orchestrate.evidence import EvidenceBuilder
from orchestrate.intent import IntentParser
from orchestrate.metrics import MetricEngine
from orchestrate.repositories import DataStore
from orchestrate.usage import _price

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def store():
    return DataStore(Config.load(ROOT))


def _run(store, case_id):
    request = store.requests_by_case[case_id]
    intent = IntentParser().parse(request)
    bundle = EvidenceBuilder(store, MetricEngine(store)).build(request, intent)
    allocator = DefaultAllocationPolicy().select(request, intent)
    allocations, unallocated = allocator.allocate(bundle, intent)
    return request, intent, bundle, allocations, unallocated


def test_budget_always_reconciles(store):
    for case_id in ("case_02", "case_01", "case_03", "case_12", "case_16", "case_26"):
        request, intent, bundle, allocations, unallocated = _run_cached(store, case_id)
        total = sum(a.allocation_usd for a in allocations)
        assert abs(total + unallocated - request.budget_usd) < 0.011, case_id


_CACHE: dict = {}


def _run_cached(store, case_id):
    if case_id not in _CACHE:
        _CACHE[case_id] = _run(store, case_id)
    return _CACHE[case_id]


def test_only_eligible_scopes_and_compliant_allocations(store):
    for case_id in ("case_01", "case_02", "case_03", "case_16"):
        request, intent, bundle, allocations, _ = _run_cached(store, case_id)
        index = bundle.candidate_index()
        for alloc in allocations:
            scope = bundle.scopes_by_id[alloc.scope_id]
            assert scope.is_eligible, (case_id, alloc)
            cand = index[(alloc.ad_variant_id, alloc.scope_id)]
            assert cand.secondary.status.value == "confirmed", (case_id, alloc)
            assert cand.secondary.meets_limit is True, (case_id, alloc)
            assert cand.primary.status.value == "confirmed", (case_id, alloc)
            assert alloc.allocation_usd <= (cand.cap_usd or float("inf")) + 0.011, (case_id, alloc)


def test_zero_budget_leaves_nothing_allocated(store):
    request, intent, bundle, allocations, unallocated = _run_cached(store, "case_34")
    assert request.budget_usd == 0
    assert allocations == []
    assert unallocated == 0


def test_unconfirmed_or_breaching_candidates_are_not_funded(store):
    request, intent, bundle, allocations, _ = _run_cached(store, "case_01")
    funded = {(a.ad_variant_id, a.scope_id) for a in allocations}
    blocked = {
        (c.ad_id, c.scope_id)
        for c in bundle.candidates
        if c.primary.status.value != "confirmed"
        or c.secondary.status.value != "confirmed"
        or c.secondary.meets_limit is not True
        or c.cap_usd == 0.0
    }
    assert blocked
    assert not (funded & blocked)


def test_reservation_picks_at_most_one_full_block(store):
    request = next(
        r for r in store.requests
        if r.objective.value == "net_value" and r.incentive_cost_usd is not None
    )
    intent = IntentParser().parse(request)
    bundle = EvidenceBuilder(store, MetricEngine(store)).build(request, intent)
    strategy = DefaultAllocationPolicy().select(request, intent)
    solution = strategy.solve(bundle, intent)
    allocations, unallocated = solution.allocations, solution.unallocated_usd
    assert solution.optimality_status == "single_reservation_heuristic"
    assert len(allocations) <= 1
    if allocations:
        assert abs(allocations[0].allocation_usd - request.budget_usd) < 0.011
        cand = bundle.candidate_index()[(allocations[0].ad_variant_id, allocations[0].scope_id)]
        assert cand.projected_net_usd > 0


def test_all_candidate_deliveries_respect_cutoff(store):
    request = store.requests_by_case["case_02"]
    intent = IntentParser().parse(request)
    bundle = EvidenceBuilder(store, MetricEngine(store)).build(request, intent)
    for cand in bundle.candidates:
        for delivery_id in cand.delivery_ids:
            assert store.delivery_by_id[delivery_id].delivery_date <= request.as_of


def test_model_pricing_uses_the_most_specific_model_identifier():
    assert _price("gpt-4o-mini") == (0.15, 0.60)
    assert _price("vendor/gpt-4o") == (2.5, 10.0)


class _FakeLLM:
    enabled = True

    def __init__(self, payload):
        self.payload = payload

    def complete(self, system, user, json_mode=False):
        return json.dumps(self.payload)


def test_optional_model_can_rewrite_creative_prose_only(store):
    request, intent, bundle, allocations, _ = _run_cached(store, "case_30")
    baseline = CreativeBuilder(store).build(bundle, intent, allocations)[0]
    model = _FakeLLM({
        "proposed_change": "Test the primary copy with an explicit starter-test instruction.",
        "reason": "This isolates the instruction while keeping the offer and CTA fixed.",
    })
    enhanced = CreativeBuilder(store, model).build(bundle, intent, allocations)[0]
    assert enhanced["ad_variant_id"] == baseline["ad_variant_id"]
    assert enhanced["element"] == baseline["element"]
    assert enhanced["source_id"] == baseline["source_id"]
    assert enhanced["reference"] == baseline["reference"]
    assert enhanced["proposed_change"] != baseline["proposed_change"]


def test_optional_model_hallucinated_numbers_are_rejected(store):
    request, intent, bundle, allocations, _ = _run_cached(store, "case_30")
    baseline = CreativeBuilder(store).build(bundle, intent, allocations)[0]
    model = _FakeLLM({
        "proposed_change": "Switch if the copy lifts conversion by 42%.",
        "reason": "A 42% lift is decisive.",
    })
    enhanced = CreativeBuilder(store, model).build(bundle, intent, allocations)[0]
    assert enhanced["proposed_change"] == baseline["proposed_change"]
    assert enhanced["reason"] == baseline["reason"]


def test_optional_model_unclosed_quote_is_rejected(store):
    request, intent, bundle, allocations, _ = _run_cached(store, "case_30")
    baseline = CreativeBuilder(store).build(bundle, intent, allocations)[0]
    model = _FakeLLM({
        "proposed_change": "Replace the copy with: 'Sign up today.",
        "reason": "This isolates the instruction while holding the offer fixed.",
    })
    enhanced = CreativeBuilder(store, model).build(bundle, intent, allocations)[0]
    assert enhanced["proposed_change"] == baseline["proposed_change"]
