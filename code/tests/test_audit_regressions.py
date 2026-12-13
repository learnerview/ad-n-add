"""Regressions for temporal, cap, evaluator, and accounting audit fixes."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from orchestrate.allocator import DefaultAllocationPolicy
from orchestrate.comparisons import ComparisonBuilder
from orchestrate.config import Config
from orchestrate.creative import CreativeBuilder
from orchestrate.domain import (
    ABTestRow,
    AdLimitRow,
    Delivery,
    OutcomeRow,
    SecondaryRow,
    VideoSegmentRow,
)
from orchestrate.evidence import EvidenceBuilder, contribution_from_reason
from orchestrate.infrastructure.container import build_container
from orchestrate.intent import IntentParser
from orchestrate.metrics import MetricEngine
from orchestrate.repositories import DataStore
from orchestrate.usage import TokenTracker

ROOT = Path(__file__).resolve().parents[2]


class DelegatingStore:
    def __init__(self, base):
        self.base = base

    def __getattr__(self, name):
        return getattr(self.base, name)


class FutureABStore(DelegatingStore):
    def __init__(self, base, row: ABTestRow, delivery: Delivery):
        super().__init__(base)
        self.row = row
        self.delivery = delivery

    def ab_for(self, case_id):
        return [*self.base.ab_for(case_id), self.row]

    def delivery_for(self, delivery_id):
        if delivery_id == self.delivery.delivery_id:
            return self.delivery
        return self.base.delivery_for(delivery_id)


class FutureCreativeStore(DelegatingStore):
    def __init__(self, base, delivery: Delivery, segment: VideoSegmentRow):
        super().__init__(base)
        self.delivery = delivery
        self.segment = segment

    def deliveries_for(self, scope_id, ad_id):
        rows = self.base.deliveries_for(scope_id, ad_id)
        if (scope_id, ad_id) == (self.delivery.scope_id, self.delivery.ad_id):
            return [*rows, self.delivery]
        return rows

    def deliveries_for_ad(self, ad_id):
        rows = self.base.deliveries_for_ad(ad_id)
        if ad_id == self.delivery.ad_id:
            return [*rows, self.delivery]
        return rows

    def delivery_for(self, delivery_id):
        if delivery_id == self.delivery.delivery_id:
            return self.delivery
        return self.base.delivery_for(delivery_id)

    def segments_for(self, delivery_id):
        rows = self.base.segments_for(delivery_id)
        if delivery_id == self.segment.delivery_id:
            return [*rows, self.segment]
        return rows


class CappedLimitStore(DelegatingStore):
    def __init__(self, base, scope_id: str, ad_id: str, row: AdLimitRow):
        super().__init__(base)
        self.scope_id = scope_id
        self.ad_id = ad_id
        self.row = row

    def limits_for(self, scope_id, ad_id):
        if (scope_id, ad_id) == (self.scope_id, self.ad_id):
            return [self.row]
        return self.base.limits_for(scope_id, ad_id)


@pytest.fixture(scope="module")
def store():
    return DataStore(Config.load(ROOT))


@pytest.fixture(scope="module")
def container():
    return build_container(Config.load(ROOT), enable_llm=False)


def _funded_plan(container, *, cost_objective: bool = False):
    for request in container.store.requests:
        if cost_objective and request.objective.value != "cost_per_outcome":
            continue
        plan = container.service.plan_case(request.case_id)
        if not plan.allocations:
            continue
        if cost_objective and not any(
            metric.get("qualifying_outcomes") for metric in plan.decision_metrics
        ):
            continue
        return request, plan
    raise AssertionError("no matching funded plan found")


def test_comparison_ignores_arm_delivery_after_cutoff(store):
    request = next(r for r in store.requests if store.ab_for(r.case_id))
    source = store.ab_for(request.case_id)[0]
    original = store.delivery_for(source.delivery_id)
    assert original is not None
    future = Delivery(
        delivery_id="delivery_future_audit",
        scope_id=original.scope_id,
        delivery_date="2099-01-01",
        impressions=1,
        clicks=1,
        interactions=1,
        video_starts=None,
        spend_usd=999.0,
        ad_id=original.ad_id,
    )
    row = ABTestRow(
        comparison_id=source.comparison_id,
        arm_id=source.arm_id,
        delivery_id=future.delivery_id,
        assignment_method=source.assignment_method,
        changed_element=source.changed_element,
        held_fixed=source.held_fixed,
        reported_on=request.as_of,
    )
    wrapped = FutureABStore(store, row, future)
    bundle = EvidenceBuilder(wrapped, MetricEngine(wrapped)).build(
        request, IntentParser().parse(request)
    )
    allocations, unallocated = DefaultAllocationPolicy().select(
        request, IntentParser().parse(request)
    ).allocate(bundle, IntentParser().parse(request))
    comparisons = ComparisonBuilder(wrapped, MetricEngine(wrapped)).build(
        bundle,
        IntentParser().parse(request),
        allocations,
        unallocated,
        [],
    )
    for comparison in comparisons:
        if comparison.get("comparison_id") != source.comparison_id:
            continue
        for arm in comparison["arm_results"]:
            assert future.delivery_id not in arm["delivery_ids"]


def test_creative_ignores_video_delivery_after_cutoff(store):
    request = store.requests_by_case["case_86"]
    intent = IntentParser().parse(request)
    bundle = EvidenceBuilder(store, MetricEngine(store)).build(request, intent)
    allocations, _ = DefaultAllocationPolicy().select(request, intent).allocate(
        bundle, intent
    )
    baseline = CreativeBuilder(store).build(bundle, intent, allocations)[0]
    ad_id = baseline["ad_variant_id"]
    scope_id = next(
        (a.scope_id for a in allocations if a.ad_variant_id == ad_id),
        next(c.scope_id for c in bundle.candidates if c.ad_id == ad_id),
    )
    future = Delivery(
        delivery_id="delivery_future_creative",
        scope_id=scope_id,
        delivery_date="2099-01-01",
        impressions=1,
        clicks=1,
        interactions=1,
        video_starts=1,
        spend_usd=0.0,
        ad_id=ad_id,
    )
    segment = VideoSegmentRow(
        segment_report_id="segment_future_creative",
        delivery_id=future.delivery_id,
        segment_start_ms=0,
        segment_end_ms=1000,
        playbacks_at_start=1,
        playbacks_at_end=1,
        cta_clicks=1_000_000,
        reported_on=request.as_of,
    )
    wrapped = FutureCreativeStore(store, future, segment)
    comparisons = CreativeBuilder(wrapped).build(bundle, intent, allocations)
    assert comparisons
    assert comparisons[0]["source_id"] != segment.segment_report_id


def test_reservation_projection_uses_feasible_cap(store):
    request = store.requests_by_case["case_59"]
    intent = IntentParser().parse(request)
    assert intent.reservation
    existing = store.limits_for("scope_340", "ad_101")
    approved = next(
        row for row in existing
        if "not approved" not in row.reason.lower()
        and "next-cycle" not in row.reason.lower()
    )
    capped = dataclasses.replace(approved, max_spend_usd=50.0)
    wrapped = CappedLimitStore(store, "scope_340", "ad_101", capped)
    bundle = EvidenceBuilder(wrapped, MetricEngine(wrapped)).build(request, intent)
    candidate = bundle.candidate_index()[("ad_101", "scope_340")]
    assert candidate.cap_usd == 50.0
    assert candidate.projected_outcomes == 7
    assert candidate.projected_net_usd == pytest.approx(10.55, abs=0.011)


def test_evaluator_uses_independent_spend_and_primary_value(container):
    request, plan = _funded_plan(container, cost_objective=True)
    funded = {(a.ad_variant_id, a.scope_id) for a in plan.allocations}
    metric = next(
        m for m in plan.decision_metrics
        if (m["ad_variant_id"], m["scope"]["scope_id"]) in funded
    )
    if request.objective.value != "cost_per_outcome" or not metric.get("qualifying_outcomes"):
        pytest.skip("case is not cost-per-outcome with outcomes")
    outcomes = metric["qualifying_outcomes"]
    inflated_spend = float(metric["spend_usd"]) + 100.0
    metric["spend_usd"] = inflated_spend
    metric["primary"]["value"] = round(inflated_spend / outcomes, 2)
    verdicts = container.evaluator.evaluate([plan])
    verdict = next(v for v in verdicts if v.case_id == request.case_id)
    assert any("spend does not match" in issue for issue in verdict.issues)


def test_evaluator_rejects_duplicate_decision_metric_key(container):
    request, plan = _funded_plan(container)
    plan.decision_metrics.append(dict(plan.decision_metrics[0]))
    verdicts = container.evaluator.evaluate([plan])
    verdict = next(v for v in verdicts if v.case_id == request.case_id)
    assert any("duplicate decision metric" in issue for issue in verdict.issues)


def test_evaluator_rejects_duplicate_plan_rows(container):
    request, plan = _funded_plan(container)
    verdicts = container.evaluator.evaluate([plan, plan])
    verdict = next(v for v in verdicts if v.case_id == request.case_id)
    assert "duplicate plan rows" in verdict.issues


def test_evaluator_rejects_unknown_evidence_source(container):
    request, plan = _funded_plan(container)
    plan.evidence_refs.append(
        {"source_id": "report_does_not_exist", "detail": "not real evidence"}
    )
    verdicts = container.evaluator.evaluate([plan])
    verdict = next(v for v in verdicts if v.case_id == request.case_id)
    assert any("not an eligible source" in issue for issue in verdict.issues)


def test_unknown_model_price_is_not_reported_as_free(tmp_path):
    tracker = TokenTracker()
    tracker.record("groq", "unknown-model-xyz", 1000, 2000)
    totals = tracker.totals()
    assert totals["unpriced_calls"] == 1
    assert totals["cost_known"] is False
    path = tmp_path / "usage.md"
    tracker.write_report(path, 1)
    text = path.read_text(encoding="utf-8")
    assert "unavailable" in text
    assert "must not be read as\nfree inference" in text

class RawMetricStore:
    def __init__(self, outcomes, secondary):
        self._outcomes = outcomes
        self._secondary = secondary

    def outcomes_for(self, delivery_id):
        return self._outcomes.get(delivery_id, [])

    def secondary_for(self, delivery_id):
        return self._secondary.get(delivery_id, [])


def _outcome(report_id, delivery_id, count, reported_on, *, stage="outcome", settles_on=None):
    return OutcomeRow(
        report_id=report_id,
        delivery_id=delivery_id,
        event="purchase",
        stage=stage,
        count=count,
        reported_on=reported_on,
        settles_on=settles_on,
        measurement_definition="test",
    )


def _secondary(report_id, delivery_id, numerator, denominator, reported_on, *, settles_on=None):
    return SecondaryRow(
        report_id=report_id,
        delivery_id=delivery_id,
        metric="uninstall_rate",
        numerator=numerator,
        denominator=denominator,
        window_days=7,
        reported_on=reported_on,
        settles_on=settles_on,
    )


def test_metric_engine_uses_latest_visible_restatement_and_prefers_outcome_stage(store):
    request = dataclasses.replace(
        store.requests_by_case["case_01"],
        as_of="2026-06-10",
        success_event="purchase",
        secondary_metric="uninstall_rate",
    )
    rows = {
        "d1": [
            _outcome("o1", "d1", 3, "2026-06-01", stage="outcome"),
            _outcome("o2", "d1", 7, "2026-06-05", stage="funnel"),
            _outcome("o3", "d1", 99, "2026-06-20", stage="outcome"),
        ]
    }
    engine = MetricEngine(RawMetricStore(rows, {}))
    outcomes, status, ids = engine.outcomes(request, ["d1"])
    assert outcomes == 3
    assert status.value == "confirmed"
    assert ids == ["o1"]


def test_metric_engine_excludes_future_settlement_and_reports_partial_window(store):
    request = dataclasses.replace(
        store.requests_by_case["case_01"],
        as_of="2026-06-10",
        success_event="purchase",
        secondary_metric="uninstall_rate",
    )
    rows = {
        "d1": [_outcome("o1", "d1", 5, "2026-06-01")],
        "d2": [_outcome("o2", "d2", 2, "2026-06-01", settles_on="2026-06-15")],
    }
    engine = MetricEngine(RawMetricStore(rows, {}))
    outcomes, status, _ = engine.outcomes(request, ["d2"])
    assert outcomes is None
    assert status.value == "pending"
    outcomes, status, _ = engine.outcomes(request, ["d1", "d2"])
    assert outcomes is None
    assert status.value == "partial_window"


def test_metric_engine_uses_latest_visible_secondary_and_partial_window(store):
    request = dataclasses.replace(
        store.requests_by_case["case_01"],
        as_of="2026-06-10",
        success_event="purchase",
        secondary_metric="uninstall_rate",
        secondary_operator="<=",
        secondary_limit_pct=10.0,
    )
    rows = {
        "d1": [
            _secondary("s1", "d1", 9, 50, "2026-06-01"),
            _secondary("s2", "d1", 5, 50, "2026-06-05"),
            _secondary("s3", "d1", 1, 50, "2026-06-20"),
        ],
        "d2": [_secondary("s4", "d2", 2, 50, "2026-06-01", settles_on="2026-06-15")],
    }
    engine = MetricEngine(RawMetricStore({}, rows))
    metric, num, den, ids = engine.secondary(request, ["d1"])
    assert metric.status.value == "confirmed"
    assert metric.value == 10.0
    assert (num, den) == (5, 50)
    assert ids == ["s2"]
    metric, _, _, _ = engine.secondary(request, ["d1", "d2"])
    assert metric.status.value == "partial_window"
    assert metric.value is None


def test_creative_surface_uses_actual_asset(store):
    builder = CreativeBuilder(store)
    video_ad = store.ad_for("ad_52")
    image_ad = store.ad_for("ad_28")
    assert video_ad is not None and image_ad is not None
    assert builder._resolve_surface(video_ad, "image") == "video"
    assert builder._resolve_surface(image_ad, "video") == "image"


def test_proposed_test_uses_creative_target_not_largest_allocation(store):
    request = store.requests_by_case["case_71"]
    intent = IntentParser().parse(request)
    bundle = EvidenceBuilder(store, MetricEngine(store)).build(request, intent)
    allocations, unallocated = DefaultAllocationPolicy().select(request, intent).allocate(
        bundle, intent
    )
    creative = CreativeBuilder(store).build(bundle, intent, allocations)
    assert creative
    assert creative[0]["ad_variant_id"] == "ad_200"
    assert max(allocations, key=lambda a: a.allocation_usd).ad_variant_id == "ad_201"
    comparisons = ComparisonBuilder(store, MetricEngine(store)).build(
        bundle, intent, allocations, unallocated, creative
    )
    proposed = next(c for c in comparisons if c.get("status") == "proposed")
    assert "ad_200" in proposed["arms"][0]
    assert "ad_200" in proposed["arms"][1]


def test_zero_budget_rationale_names_the_real_reason(container):
    plan = container.service.plan_case("case_34")
    assert "budget is $0" in plan.rationale.lower()
    assert "confirmed evidence" not in plan.rationale.lower()


def test_partial_budget_rationale_matches_cap_reason(container):
    plan = container.service.plan_case("case_37")
    assert plan.unallocated_budget_usd > 0
    assert "caps are exhausted" in plan.rationale.lower()


def test_creative_reference_includes_the_observed_segment_metric(container):
    plan = container.service.plan_case("case_86")
    rec = plan.creative_recommendations[0]
    ref = next(r for r in plan.evidence_refs if r["source_id"] == rec["source_id"])
    assert "CTA clicks" in ref["detail"]
    assert "playbacks" in ref["detail"]


def test_proposed_test_checks_decision_deadline(store):
    def proposed_for(deadline_text: str):
        base = store.requests_by_case["case_636"]
        request = dataclasses.replace(
            base, question=f"{base.question} Start the test {deadline_text}."
        )
        intent = IntentParser().parse(request)
        assert intent.test_deadline
        bundle = EvidenceBuilder(store, MetricEngine(store)).build(request, intent)
        allocations, unallocated = DefaultAllocationPolicy().select(
            request, intent
        ).allocate(bundle, intent)
        creative = CreativeBuilder(store).build(bundle, intent, allocations)
        comparisons = ComparisonBuilder(store, MetricEngine(store)).build(
            bundle, intent, allocations, unallocated, creative
        )
        return next(c for c in comparisons if c.get("status") == "proposed")

    feasible = proposed_for("before 24 November 2026")
    assert feasible["timing_feasible"] is True
    infeasible = proposed_for("before 30 September 2026")
    assert infeasible["timing_feasible"] is False
    assert "timing_note" in infeasible


def test_contribution_extraction_is_consistent(store):
    assert contribution_from_reason(
        "The signed contribution is $22 per qualifying unit."
    ) == 22.0
    assert contribution_from_reason("The contribution is $22.") is None
    request = store.requests_by_case["case_36"]
    intent = IntentParser().parse(request)
    bundle = EvidenceBuilder(store, MetricEngine(store)).build(request, intent)
    candidate = next(c for c in bundle.candidates if c.ad_id == "ad_09")
    builder = ComparisonBuilder(store, MetricEngine(store))
    assert builder._arm_contribution(bundle, intent, candidate.delivery_ids) == 22.0


def test_evaluator_recomputes_metrics_without_shared_metric_engine(container, monkeypatch):
    request, plan = _funded_plan(container)

    def boom(*args, **kwargs):
        raise AssertionError("evaluator must not call MetricEngine")

    monkeypatch.setattr(MetricEngine, "outcomes", boom)
    monkeypatch.setattr(MetricEngine, "secondary", boom)
    verdict = next(
        v for v in container.evaluator.evaluate([plan]) if v.case_id == request.case_id
    )
    assert verdict.overall == "pass", verdict.issues


def test_evaluator_rejects_creative_surface_asset_mismatch(container):
    plan = container.service.plan_case("case_86")
    plan.creative_recommendations[0]["element"] = "product image"
    verdict = next(
        v for v in container.evaluator.evaluate([plan]) if v.case_id == plan.case_id
    )
    assert any("does not match" in issue for issue in verdict.issues)
