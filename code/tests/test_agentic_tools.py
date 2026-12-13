"""Agentic native tool-calling path and guardrail tests (no live provider calls)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestrate.agentic import AgenticDecisionAgent
from orchestrate.config import Config
from orchestrate.infrastructure.container import build_container
from orchestrate.llm import ToolCall, ToolCompletion

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def container():
    return build_container(Config.load(ROOT), enable_llm=False)


def _bundle_and_request(container):
    request = container.store.requests_by_case["case_01"]
    intent = container.pipeline.intent_parser.parse(request)
    bundle = container.pipeline.evidence_builder.build(request, intent)
    candidate = next(c for c in bundle.candidates if c.fundable)
    return request, intent, bundle, candidate


class FakeToolGateway:
    enabled = True
    supports_tool_calling = True

    def __init__(self, steps):
        self._steps = list(steps)
        self.calls = 0

    def chat_with_tools(self, messages, tools):
        self.calls += 1
        if not self._steps:
            return ToolCompletion(content=None, tool_calls=[])
        return self._steps.pop(0)


def test_native_tool_loop_reaches_agentic_decision(container):
    request, intent, bundle, candidate = _bundle_and_request(container)
    pair = {"ad_id": candidate.ad_id, "scope_id": candidate.scope_id}
    ref = candidate.outcome_report_ids[0]
    gateway = FakeToolGateway(
        [
            ToolCompletion(
                content=None,
                tool_calls=[
                    ToolCall(
                        id="c1",
                        name="inspect_candidate",
                        arguments=json.dumps(pair),
                    )
                ],
            ),
            ToolCompletion(
                content=None,
                tool_calls=[
                    ToolCall(
                        id="c2",
                        name="submit_recommendation",
                        arguments=json.dumps(
                            {
                                "priorities": [{**pair, "evidence_refs": [ref]}],
                                "deferred": [],
                                "decision_summary": "Fund the strongest inspected candidate.",
                            }
                        ),
                    )
                ],
            ),
        ]
    )
    agent = AgenticDecisionAgent(gateway, container.store)

    advice = agent.advise(request, bundle, intent)

    assert advice.mode == "agentic"
    assert advice.priorities == [(candidate.ad_id, candidate.scope_id)]
    assert advice.model_calls == 2
    assert [tool["tool"] for tool in advice.tools_used] == ["inspect_candidate"]
    assert ref in advice.tools_used[0]["source_ids"]


def test_native_tool_loop_rejects_uninspected_citations(container):
    request, intent, bundle, candidate = _bundle_and_request(container)
    pair = {"ad_id": candidate.ad_id, "scope_id": candidate.scope_id}
    gateway = FakeToolGateway(
        [
            ToolCompletion(
                content=None,
                tool_calls=[
                    ToolCall(
                        id="c1",
                        name="submit_recommendation",
                        arguments=json.dumps(
                            {
                                "priorities": [{**pair, "evidence_refs": ["fabricated_report"]}],
                                "deferred": [],
                                "decision_summary": "Fund the candidate.",
                            }
                        ),
                    )
                ],
            )
        ]
    )
    agent = AgenticDecisionAgent(gateway, container.store)

    advice = agent.advise(request, bundle, intent)

    assert advice.mode == "local_evidence_fallback"
    assert advice.fallback_reason == "invalid_candidate_recommendation"


def test_native_tool_loop_repairs_tool_name_citations_after_inspection(container):
    request, intent, bundle, candidate = _bundle_and_request(container)
    pair = {"ad_id": candidate.ad_id, "scope_id": candidate.scope_id}
    ref = candidate.outcome_report_ids[0]
    gateway = FakeToolGateway(
        [
            ToolCompletion(
                content=None,
                tool_calls=[ToolCall(id="c1", name="inspect_candidate", arguments=json.dumps(pair))],
            ),
            ToolCompletion(
                content=None,
                tool_calls=[
                    ToolCall(
                        id="c2",
                        name="submit_recommendation",
                        arguments=json.dumps(
                            {
                                "priorities": [{**pair, "evidence_refs": ["inspect_candidate"]}],
                                "deferred": [],
                                "decision_summary": "Fund the strongest inspected candidate.",
                            }
                        ),
                    )
                ],
            ),
        ]
    )
    agent = AgenticDecisionAgent(gateway, container.store)

    advice = agent.advise(request, bundle, intent)

    assert advice.mode == "agentic"
    assert advice.priorities == [(candidate.ad_id, candidate.scope_id)]
    assert ref in advice.priority_evidence[0]["evidence_refs"]
    assert all(ref != "inspect_candidate" for ref in advice.priority_evidence[0]["evidence_refs"])


def test_validate_final_truncates_overlong_summary():
    key = ("ad_1", "scope_1")
    advice = AgenticDecisionAgent._validate_final(
        {
            "priorities": [{"ad_id": "ad_1", "scope_id": "scope_1", "evidence_refs": ["report_1"]}],
            "deferred": [],
            "decision_summary": "evidence " * 200,
        },
        {key},
        {key: {"report_1"}},
    )

    assert advice is not None
    assert advice.mode == "agentic"
    assert 0 < len(advice.decision_summary) <= 600
