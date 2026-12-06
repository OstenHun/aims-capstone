from __future__ import annotations

import asyncio
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from aims_graph_agent.app import create_app
from aims_graph_agent.graph_catalog import ACTIVE_GRAPH_GENERATION, DEFAULT_GRAPH_CATALOG
from aims_graph_agent.llm import AimsLiteLLMPlanner
from aims_graph_agent.planner import DeterministicPlanner, THANOS_ANSWER
from aims_graph_agent.registry import RunRegistry
from aims_graph_agent.schemas import RunRequest
from aims_graph_agent.streaming import stream_run
from tests.sse_helpers import parse_sse


def test_cancel_endpoint_is_idempotent_while_run_is_active() -> None:
    registry = RunRegistry()
    run_id = uuid4()
    assert registry.register(str(run_id))

    with TestClient(create_app(registry=registry)) as client:
        first = client.post(f"/v1/agent/runs/{run_id}/cancel")
        second = client.post(f"/v1/agent/runs/{run_id}/cancel")

    assert first.status_code == 202
    assert first.json() == {
        "run_id": str(run_id),
        "status": "cancellation_requested",
    }
    assert second.status_code == 202
    assert registry.is_cancelled(str(run_id))
    registry.finish(str(run_id))


def test_cancel_unknown_run_returns_404() -> None:
    with TestClient(create_app()) as client:
        response = client.post(f"/v1/agent/runs/{uuid4()}/cancel")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "run_not_active"


def test_pre_cancelled_stream_emits_noop_then_terminal_error() -> None:
    registry = RunRegistry()
    run_id = uuid4()
    registry.register(str(run_id))
    registry.request_cancel(str(run_id))
    request = RunRequest(
        thread_id="thread:cancel",
        question="AMS에서 Thanos를 왜 도입했어?",
        graph_generation=ACTIVE_GRAPH_GENERATION,
    )

    async def collect() -> bytes:
        chunks = [
            chunk
            async for chunk in stream_run(
                request=request,
                run_id=run_id,
                registry=registry,
                catalog=DEFAULT_GRAPH_CATALOG,
                planner=DeterministicPlanner(),
            )
        ]
        return b"".join(chunks)

    events = parse_sse(asyncio.run(collect()))
    assert [event["type"] for event in events] == [
        "run.started",
        "graph.noop",
        "run.error",
    ]
    assert events[1]["payload"]["reason"] == "cancelled"
    assert events[1]["payload"]["fallback"] == "show_overview"
    assert events[-1]["payload"]["code"] == "run_cancelled"
    assert registry.active_count() == 0


class _WaitingAnswerClient:
    def __init__(self):
        self.started = asyncio.Event()
        self.cleaned_up = asyncio.Event()

    async def answer(self, question: str) -> str:
        self.started.set()
        try:
            await asyncio.Future()
        finally:
            self.cleaned_up.set()

    async def aclose(self) -> None:
        pass


def _pending_stream(client):
    registry = RunRegistry()
    run_id = uuid4()
    registry.register(str(run_id))
    stream = stream_run(
        request=RunRequest(
            thread_id="thread:cancel",
            question="AMS에서 Thanos를 왜 도입했어?",
            graph_generation=ACTIVE_GRAPH_GENERATION,
        ),
        run_id=run_id,
        registry=registry,
        catalog=DEFAULT_GRAPH_CATALOG,
        planner=AimsLiteLLMPlanner(client),
    )
    return stream, registry, run_id


@pytest.mark.anyio
async def test_cancellation_during_provider_wait_cleans_up_without_graph_command() -> None:
    client = _WaitingAnswerClient()
    stream, registry, run_id = _pending_stream(client)

    async def collect():
        return b"".join([frame async for frame in stream])

    consumer = asyncio.create_task(collect())
    await asyncio.wait_for(client.started.wait(), timeout=1)
    registry.request_cancel(str(run_id))
    body = await asyncio.wait_for(consumer, timeout=1)
    events = parse_sse(body)

    assert [event["type"] for event in events] == ["run.started", "graph.noop", "run.error"]
    assert events[1]["payload"]["reason"] == "cancelled"
    assert events[-1]["payload"]["code"] == "run_cancelled"
    assert client.cleaned_up.is_set()
    assert registry.active_count() == 0


@pytest.mark.anyio
@pytest.mark.parametrize("provider_fails", [False, True])
async def test_cancel_wins_when_provider_finishes_at_the_same_time(provider_fails) -> None:
    class FinishingClient:
        async def answer(self, question):
            registry.request_cancel(str(run_id))
            if provider_fails:
                raise RuntimeError("RAW_ERROR_SENTINEL")
            return "late answer"

    stream, registry, run_id = _pending_stream(FinishingClient())
    body = b"".join([frame async for frame in stream])
    events = parse_sse(body)
    assert [event["type"] for event in events] == ["run.started", "graph.noop", "run.error"]
    assert events[-1]["payload"]["code"] == "run_cancelled"
    assert b"RAW_ERROR_SENTINEL" not in body
    assert registry.active_count() == 0


@pytest.mark.anyio
async def test_disconnected_stream_cancels_and_reaps_the_provider_task() -> None:
    client = _WaitingAnswerClient()
    stream, registry, _ = _pending_stream(client)

    async def collect():
        return [frame async for frame in stream]

    consumer = asyncio.create_task(collect())
    await asyncio.wait_for(client.started.wait(), timeout=1)
    consumer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(consumer, timeout=1)

    assert client.cleaned_up.is_set()
    assert registry.active_count() == 0


@pytest.mark.anyio
@pytest.mark.parametrize("cancel_after", ["last_delta", "answer.completed"])
async def test_cancellation_between_final_events_prevents_success(cancel_after) -> None:
    class ImmediateClient:
        async def answer(self, question):
            return THANOS_ANSWER

    stream, registry, run_id = _pending_stream(ImmediateClient())
    frames = []
    answer = ""
    async for frame in stream:
        frames.append(frame)
        event = parse_sse(frame)[0]
        if event["type"] == "answer.delta":
            answer += event["payload"]["text"]
            if cancel_after == "last_delta" and answer == THANOS_ANSWER:
                registry.request_cancel(str(run_id))
        elif event["type"] == "answer.completed" and cancel_after == "answer.completed":
            registry.request_cancel(str(run_id))

    events = parse_sse(b"".join(frames))
    types = [event["type"] for event in events]
    assert events[-1]["type"] == "run.error"
    assert events[-1]["payload"]["code"] == "run_cancelled"
    assert "run.completed" not in types
    if cancel_after == "last_delta":
        assert "answer.completed" not in types
    assert registry.active_count() == 0
