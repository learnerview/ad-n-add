"""Production-boundary tests: service, comparisons, atomic output, API."""
from __future__ import annotations

import csv
import dataclasses
import json
from pathlib import Path

import pytest

from orchestrate.application.service import UnknownCaseError
from orchestrate.application.validation import RequestValidationError, validate_request
from orchestrate.config import Config
from orchestrate.infrastructure.container import build_container
from orchestrate.infrastructure.dataset import readiness
from orchestrate.io_utils import COLUMNS, write_agent_traces, write_output
from orchestrate.ports import EvidenceCatalog, PlanBuilder

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def container():
    return build_container(Config.load(ROOT), enable_llm=False)


def test_completed_comparisons_are_attributed_correctly(container):
    cases = [r.case_id for r in container.store.requests if r.case_id in container.store.ab_by_case]
    assert cases
    analyzed = 0
    for case_id in cases:
        plan = container.service.plan_case(case_id)
        for comparison in plan.comparisons:
            if comparison["status"] != "analyzed":
                continue
            analyzed += 1
            assert not (set(comparison["varied"]) & set(comparison["held_fixed"])), case_id
            assert len(comparison["arms"]) >= 2, case_id
            assert len(comparison["arm_results"]) == len(comparison["arms"]), case_id
            for arm in comparison["arm_results"]:
                assert arm["delivery_ids"], case_id
                assert arm["delivery_ids"] == sorted(arm["delivery_ids"]), case_id
                if len(arm["delivery_ids"]) > 1:
                    assert "pooled" in comparison["finding"], case_id
    assert analyzed >= 90


def test_composition_uses_ports_and_service_case_boundary(container):
    assert isinstance(container.store, EvidenceCatalog)
    assert isinstance(container.pipeline, PlanBuilder)
    assert "store" not in {field.name for field in dataclasses.fields(container.pipeline)}
    view = container.service.case_view("case_01")
    assert view.request.case_id == "case_01"
    assert view.brief
    with pytest.raises(UnknownCaseError):
        container.service.case_view("case_missing")


def test_plan_trace_contains_decision_audit(container):
    plan = container.service.plan_case("case_01")
    request = container.store.requests_by_case["case_01"]
    audit = plan.trace["audit"]
    assert audit["as_of"] == request.as_of
    assert audit["budget_usd"] == round(request.budget_usd, 2)
    assert audit["funded_placements"] == len(plan.allocations)
    assert len(audit["allocations"]) == len(plan.allocations)
    grades = audit["evidence_grade_counts"]
    assert grades["A"] + grades["B"] + grades["C"] == len(plan.allocations)
    for row in audit["allocations"]:
        assert row["evidence_grade"] in ("A", "B", "C")
        assert isinstance(row["risk_flags"], list)
        assert row["support_counts"]["deliveries"] >= 1


def test_service_rejects_unknown_and_invalid_requests(container):
    with pytest.raises(UnknownCaseError):
        container.service.plan_case("case_missing")
    request = container.store.requests[0]
    bad = dataclasses.replace(request, budget_usd=-1)
    with pytest.raises(RequestValidationError):
        validate_request(bad)


def test_batch_isolates_failures_and_clamps_fallback(container):
    good = container.store.requests[0]
    bad = dataclasses.replace(container.store.requests[1], budget_usd=-1)
    result = container.service.plan_batch([good, bad], fallback=True)
    assert result.completed == 2
    assert result.failed == 1
    fallback = result.plans[1]
    assert fallback.allocations == []
    assert fallback.unallocated_budget_usd >= 0


def test_batch_limit_is_enforced(container):
    from orchestrate.application.service import PlanningService

    service = PlanningService(
        builder=container.pipeline,
        catalog=container.store,
        evaluator=container.evaluator,
        max_batch=1,
    )
    with pytest.raises(RequestValidationError):
        service.plan_batch(container.store.requests[:2])


def test_atomic_csv_writer_uses_contract(tmp_path, container):
    path = tmp_path / "output.csv"
    plan = container.service.plan_case(container.store.requests[0].case_id)
    assert write_output([plan], path) == 1
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == COLUMNS
    assert rows[1][0] == plan.case_id
    assert json.loads(rows[1][1]) == [
        {
            "ad_variant_id": a.ad_variant_id,
            "scope": {"scope_id": a.scope_id},
            "allocation_usd": round(a.allocation_usd, 2),
        }
        for a in plan.allocations
    ]
    assert not list(tmp_path.glob(".*.tmp"))


def test_agent_trace_writer_persists_one_auditable_record_per_plan(tmp_path, container):
    plans = [
        container.service.plan_case(case_id)
        for case_id in ("case_36", "case_37")
    ]
    path = tmp_path / "agent_traces.jsonl"

    assert write_agent_traces(plans, path) == 2
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [row["case_id"] for row in rows] == ["case_36", "case_37"]
    assert all(row["trace"]["agentic_decision"]["mode"] == "local_evidence_fallback" for row in rows)
    assert not list(tmp_path.glob(".*.tmp"))


def test_readiness_reports_missing_assets(tmp_path):
    report = readiness(tmp_path)
    assert report["ready"] is False
    assert "marketing_requests.csv" in report["missing"]


def test_api_bearer_token_guard(container):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from orchestrate.interfaces.api import create_app

    cfg = dataclasses.replace(container.config, service_token="test-token")
    secured = build_container(cfg, enable_llm=False)
    with TestClient(create_app(secured)) as client:
        assert client.post("/v1/plans", json={"case_id": "case_01"}).status_code == 401
        ok = client.post(
            "/v1/plans",
            json={"case_id": "case_01"},
            headers={"Authorization": "Bearer test-token"},
        )
        assert ok.status_code == 200, ok.text
        assert client.get("/healthz").status_code == 200


def test_api_fails_closed_without_token_when_auth_required(container):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from orchestrate.interfaces.api import create_app

    cfg = dataclasses.replace(container.config, service_token="", require_auth=True)
    secured = build_container(cfg, enable_llm=False)
    with TestClient(create_app(secured)) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/v1/meta").status_code == 503
        assert client.get("/v1/cases").status_code == 503
        assert client.post("/v1/plans", json={"case_id": "case_01"}).status_code == 503


def test_api_health_plan_batch_and_ad_hoc(container):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from orchestrate.interfaces.api import create_app

    open_container = build_container(
        dataclasses.replace(container.config, service_token="", require_auth=False),
        enable_llm=False,
    )
    app = create_app(open_container)
    assert fastapi.FastAPI is type(app)
    with TestClient(app) as client:
        assert client.get("/healthz").json()["status"] == "ok"
        assert client.get("/readyz").json()["status"] == "ready"
        meta = client.get("/v1/meta").json()
        assert meta["planner_mode"] == "local_evidence_fallback"
        assert meta["decision_agent"] == "bounded_read_only_tools"
        assert meta["auth_required"] is False
        cases = client.get("/v1/cases").json()
        assert cases["count"] == len(open_container.service.case_ids())
        case_view = client.get("/v1/cases/case_01")
        assert case_view.status_code == 200
        assert case_view.json()["brief"]
        assert client.get("/v1/cases/missing").status_code == 404

        response = client.post("/v1/plans", json={"case_id": "case_01"})
        assert response.status_code == 200, response.text
        plan = response.json()
        assert plan["case_id"] == "case_01"
        assert isinstance(plan["allocations"], list)

        assert client.post("/v1/plans", json={"case_id": "missing"}).status_code == 404
        scenario = client.post(
            "/v1/plans", json={"case_id": "case_01", "budget_usd": 1}
        )
        assert scenario.status_code == 200, scenario.text
        assert scenario.json()["unallocated_budget_usd"] >= 0
        assert client.post("/v1/plans", json={"budget_usd": 1}).status_code == 422

        batch = client.post(
            "/v1/plans/batch", json={"case_ids": ["case_01", "case_02", "missing"]}
        )
        assert batch.status_code == 200
        payload = batch.json()
        assert payload["requested"] == 3
        assert payload["completed"] == 2
        assert payload["failed"] == 1

        request = container.store.requests_by_case["case_01"]
        ad_hoc = {
            "case_id": request.case_id,
            "campaign_id": request.campaign_id,
            "question": request.question,
            "as_of": request.as_of,
            "decision_deadline": request.decision_deadline,
            "budget_usd": request.budget_usd,
            "objective": request.objective.value,
            "success_event": request.success_event,
            "outcome_value_usd": request.outcome_value_usd,
            "incentive_cost_usd": request.incentive_cost_usd,
            "secondary_metric": request.secondary_metric,
            "secondary_operator": request.secondary_operator,
            "secondary_limit_pct": request.secondary_limit_pct,
        }
        ad_hoc_response = client.post("/v1/plans", json=ad_hoc)
        assert ad_hoc_response.status_code == 200, ad_hoc_response.text
        assert ad_hoc_response.json()["case_id"] == "case_01"
