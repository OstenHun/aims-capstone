from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from aims_graph_agent.app import create_app
from aims_graph_agent.graph_catalog import (
    ACTIVE_GRAPH_GENERATION,
    THANOS_EDGE_IDS,
    THANOS_NODE_IDS,
    THANOS_RELATION_TYPES,
)
from aims_graph_agent.planner import (
    INTERNAL_TRACE_SENTINEL,
    PlannedResponse,
    deterministic_command_id,
)
from aims_graph_agent.schemas import GraphCommandPayload, GraphTargets, RunRequest
from tests.sse_helpers import parse_sse


def _request(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "protocol_version": "aims.agent.v1",
        "thread_id": "thread:demo",
        "question": "AMS에서 Thanos를 왜 도입했어?",
        "graph_generation": ACTIVE_GRAPH_GENERATION,
        "visible_graph": {
            "node_ids": ["project-ams", "technology-thanos"],
            "edge_ids": ["decision-thanos"],
            "relation_types": ["SELECTED_TECHNOLOGY"],
        },
    }
    body.update(overrides)
    return body


def _event_types(events: list[dict[str, Any]]) -> list[str]:
    return [event["type"] for event in events]


def test_thanos_fixture_is_command_first_and_semantically_valid() -> None:
    with TestClient(create_app()) as client:
        response = client.post("/v1/agent/runs", json=_request())

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache, no-transform"
    assert response.headers["x-accel-buffering"] == "no"

    events = parse_sse(response.content)
    types = _event_types(events)
    assert types[:3] == ["run.started", "graph.command", "answer.started"]
    assert types[-2:] == ["answer.completed", "run.completed"]
    assert set(types[3:-2]) == {"answer.delta"}
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    assert len({event["run_id"] for event in events}) == 1
    assert response.headers["x-aims-run-id"] == events[0]["run_id"]

    command = events[1]["payload"]
    assert command["command_id"] == str(deterministic_command_id())
    assert command["targets"]["node_ids"] == [
        "project-ams",
        "decision-metrics-retention",
        "technology-thanos",
        "rationale-long-term-retention",
        "document-ams-final-report",
    ]
    assert set(command["targets"]["node_ids"]) == set(THANOS_NODE_IDS)
    assert command["targets"]["edge_ids"] == [
        "ams-decision",
        "decision-thanos",
        "thanos-rationale",
        "rationale-document",
    ]
    assert set(command["targets"]["edge_ids"]) == set(THANOS_EDGE_IDS)
    assert command["relation_types"] == [
        "HAS_DECISION",
        "SELECTED_TECHNOLOGY",
        "EXPLAINED_BY",
        "DOCUMENTED_IN",
    ]
    assert set(command["relation_types"]) == set(THANOS_RELATION_TYPES)
    assert command["fallback"] == "show_overview"

    answer = "".join(
        event["payload"]["text"]
        for event in events
        if event["type"] == "answer.delta"
    )
    assert "Prometheus" in answer
    assert "학기 종료 후" in answer
    assert INTERNAL_TRACE_SENTINEL not in response.text


@pytest.mark.parametrize(
    "question",
    [
        "Why was Thanos adopted?",
        "AMS에서 Thanos를 왜 도입했어?",
        "AMS에서 타노스를 왜 도입했어?",
    ],
)
def test_thanos_question_variants_use_the_same_fixture(question: str) -> None:
    with TestClient(create_app()) as client:
        response = client.post(
            "/v1/agent/runs",
            json=_request(question=question),
        )

    events = parse_sse(response.content)
    assert events[1]["type"] == "graph.command"
    assert events[1]["payload"]["command_id"] == str(deterministic_command_id())


@pytest.mark.parametrize(
    "visible_graph",
    [
        {"node_ids": ["missing-node"]},
        {"edge_ids": ["missing-edge"]},
        {"relation_types": ["MISSING_RELATION"]},
    ],
)
def test_unknown_visible_graph_ids_fall_back_to_noop(
    visible_graph: dict[str, list[str]],
) -> None:
    with TestClient(create_app()) as client:
        response = client.post(
            "/v1/agent/runs",
            json=_request(visible_graph=visible_graph),
        )

    events = parse_sse(response.content)
    assert _event_types(events)[:3] == [
        "run.started",
        "graph.noop",
        "answer.started",
    ]
    assert events[1]["payload"] == {
        "reason": "invalid_graph_context",
        "fallback": "show_overview",
    }
    assert _event_types(events)[-1] == "run.completed"


def test_unknown_generation_falls_back_to_noop() -> None:
    with TestClient(create_app()) as client:
        response = client.post(
            "/v1/agent/runs",
            json=_request(graph_generation="unknown-generation"),
        )

    events = parse_sse(response.content)
    assert events[1]["type"] == "graph.noop"
    assert events[1]["payload"]["reason"] == "invalid_graph_context"
    assert events[1]["payload"]["fallback"] == "show_overview"


class _InvalidSemanticPlanner:
    async def plan(self, request: RunRequest) -> PlannedResponse:
        del request
        return PlannedResponse(
            graph_action=GraphCommandPayload(
                command_id=uuid4(),
                targets=GraphTargets(
                    node_ids=["node-not-in-generation"],
                    edge_ids=["edge-not-in-generation"],
                ),
                relation_types=["RELATION_NOT_IN_GENERATION"],
            ),
            answer="This raw plan must be replaced by the safe fallback answer.",
        )


def test_semantically_invalid_planner_command_is_never_emitted() -> None:
    with TestClient(create_app(planner=_InvalidSemanticPlanner())) as client:
        response = client.post("/v1/agent/runs", json=_request())

    events = parse_sse(response.content)
    assert events[1]["type"] == "graph.noop"
    assert events[1]["payload"]["reason"] == "invalid_planner_command"
    assert "node-not-in-generation" not in response.text
    assert "edge-not-in-generation" not in response.text
    assert "RELATION_NOT_IN_GENERATION" not in response.text


class _ExplodingPlanner:
    async def plan(self, request: RunRequest) -> PlannedResponse:
        del request
        raise RuntimeError("RAW SECRET AND MODEL TRACE")


def test_planner_exception_becomes_sanitized_terminal_error() -> None:
    with TestClient(create_app(planner=_ExplodingPlanner())) as client:
        response = client.post("/v1/agent/runs", json=_request())

    events = parse_sse(response.content)
    assert _event_types(events) == ["run.started", "run.error"]
    assert events[-1]["payload"] == {
        "code": "internal_error",
        "message": "The run failed before completion.",
        "retryable": False,
    }
    assert "RAW SECRET" not in response.text


def test_unsupported_question_uses_noop_but_completes() -> None:
    with TestClient(create_app()) as client:
        response = client.post(
            "/v1/agent/runs",
            json=_request(question="OpenStack 오류를 어떻게 조사해?"),
        )

    events = parse_sse(response.content)
    assert events[1]["type"] == "graph.noop"
    assert events[1]["payload"]["reason"] == "unsupported_question"
    assert events[-1]["type"] == "run.completed"
