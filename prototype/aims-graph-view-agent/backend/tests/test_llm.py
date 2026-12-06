from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import httpx2
from fastapi.testclient import TestClient
from openai import APIStatusError, DefaultAsyncHttpxClient
import pytest

from aims_graph_agent import llm
from aims_graph_agent.app import create_app
from aims_graph_agent.graph_catalog import ACTIVE_GRAPH_GENERATION, DEFAULT_GRAPH_CATALOG
from aims_graph_agent.llm import (
    AimsLiteLLMPlanner,
    LLMConfigurationError,
    LLMSettings,
    OpenAIResponsesAnswerClient,
    planner_from_environment,
)
from aims_graph_agent.planner import DeterministicPlanner
from aims_graph_agent.registry import RunRegistry
from aims_graph_agent.schemas import GraphCommandPayload, GraphNoopPayload, RunRequest
from aims_graph_agent.streaming import stream_run
from tests.sse_helpers import parse_sse


BASE_URL = "https://llm.aolda.net/v1"
MODEL = "aolda/aolda-routing-v1"


def _environment(**overrides: str) -> dict[str, str]:
    return {
        "AOLDA_AIMS_API_KEY": "test-key",
        "AIMS_LLM_BASE_URL": BASE_URL,
        "AIMS_LLM_MODEL": MODEL,
        **overrides,
    }


def _set_policy(tmp_path, monkeypatch, base_url: str, model: str) -> None:
    policy = tmp_path / "policy"
    policy.mkdir()
    (policy / "aolda-responses.json").write_text(
        json.dumps({"base_url": base_url, "model": model}), encoding="utf-8",
    )
    monkeypatch.setattr(llm, "files", lambda _package: tmp_path)


def _request(question: str = "AMS에서 Thanos를 왜 도입했어?") -> RunRequest:
    return RunRequest(
        thread_id="thread:llm-test",
        question=question,
        graph_generation=ACTIVE_GRAPH_GENERATION,
    )


class _StubAnswerClient:
    def __init__(self, answer: str) -> None:
        self.answer_text = answer
        self.questions: list[str] = []

    async def answer(self, question: str) -> str:
        self.questions.append(question)
        return self.answer_text

    async def aclose(self) -> None:
        pass


def _response(text: str = "합성 근거 답변", status: str | None = "completed") -> dict:
    return {
        "id": "resp_test",
        "object": "response",
        "created_at": 1,
        "model": MODEL,
        "status": status,
        "error": None,
        "incomplete_details": {"reason": "max_output_tokens"} if status == "incomplete" else None,
        "output": [{
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }],
    }


@asynccontextmanager
async def _mock_client(monkeypatch, handler, *, timeout_seconds: float = 30, environment=None):
    def http_client(**kwargs):
        return DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler), **kwargs)

    monkeypatch.setattr(llm, "DefaultAsyncHttpxClient", http_client)
    settings = LLMSettings.from_environment(_environment() if environment is None else environment)
    client = OpenAIResponsesAnswerClient(replace(settings, timeout_seconds=timeout_seconds))
    try:
        yield client
    finally:
        await client.aclose()


async def _collect(planner, request: RunRequest) -> bytes:
    registry = RunRegistry()
    run_id = uuid4()
    registry.register(str(run_id))
    frames = [frame async for frame in stream_run(
        request=request,
        run_id=run_id,
        registry=registry,
        catalog=DEFAULT_GRAPH_CATALOG,
        planner=planner,
    )]
    assert registry.active_count() == 0
    return b"".join(frames)


def test_llm_is_disabled_by_default() -> None:
    assert isinstance(planner_from_environment({}), DeterministicPlanner)


@pytest.mark.parametrize("enabled", ["true", "yes", "2", ""])
def test_llm_enable_flag_is_exact(enabled: str) -> None:
    with pytest.raises(LLMConfigurationError):
        planner_from_environment({"AIMS_LLM_ENABLED": enabled})


@pytest.mark.parametrize("missing", ["AOLDA_AIMS_API_KEY", "AIMS_LLM_BASE_URL", "AIMS_LLM_MODEL"])
def test_enabled_llm_requires_connection_settings(missing: str) -> None:
    environment = _environment(AIMS_LLM_ENABLED="1")
    del environment[missing]
    with pytest.raises(LLMConfigurationError, match=missing):
        planner_from_environment(environment)


def test_settings_repr_never_contains_key() -> None:
    settings = LLMSettings.from_environment(_environment(AOLDA_AIMS_API_KEY="secret-sentinel"))

    assert "secret-sentinel" not in repr(settings)


@pytest.mark.parametrize(
    "overrides",
    [
        {"AIMS_LLM_BASE_URL": "http://llm.aolda.net/v1"},
        {"AIMS_LLM_BASE_URL": "https://example.com/v1"},
        {"AIMS_LLM_BASE_URL": "https://llm.aolda.net/manage/llm"},
        {"AIMS_LLM_BASE_URL": "https://llm.aolda.net:8443/v1"},
        {"AIMS_LLM_BASE_URL": "https://llm.aolda.net:invalid/v1"},
        {"AIMS_LLM_BASE_URL": "https://llm.aolda.net:99999/v1"},
        {"AIMS_LLM_BASE_URL": "https://user:password@llm.aolda.net/v1"},
        {"AIMS_LLM_BASE_URL": "https://llm.aolda.net/v1?next=other"},
        {"AIMS_LLM_BASE_URL": "https://llm.aolda.net/v1#other"},
        {"AIMS_LLM_MODEL": "unapproved-model"},
    ],
)
def test_settings_reject_unapproved_routes_and_models(overrides: dict[str, str]) -> None:
    with pytest.raises(LLMConfigurationError):
        LLMSettings.from_environment(_environment(**overrides))


def test_settings_accept_and_canonicalize_standard_https_port() -> None:
    settings = LLMSettings.from_environment(_environment(AIMS_LLM_BASE_URL="https://llm.aolda.net:443/v1/"))
    assert settings.base_url == BASE_URL


def test_approval_policy_cannot_enable_plain_http(tmp_path, monkeypatch) -> None:
    base_url = "http://test-gateway.example/v1"
    _set_policy(tmp_path, monkeypatch, base_url, MODEL)
    with pytest.raises(LLMConfigurationError, match="must be an HTTPS /v1 inference base URL"):
        LLMSettings.from_environment(_environment(AIMS_LLM_BASE_URL=base_url))


@pytest.mark.anyio
@pytest.mark.parametrize("question", [
    "AMS에서 Thanos를 왜 도입했어?",
    "AMS에서 타노스를 왜 도입했어?",
    "Why was Thanos adopted?",
])
async def test_llm_replaces_only_supported_fixture_answer(question: str) -> None:
    client = _StubAnswerClient("검증된 합성 근거에 따른 답변")
    planner = AimsLiteLLMPlanner(client)

    plan = await planner.plan(_request(question))

    assert isinstance(plan.graph_action, GraphCommandPayload)
    assert plan.answer == "검증된 합성 근거에 따른 답변"
    assert client.questions == [question]
    assert plan.citations


@pytest.mark.anyio
@pytest.mark.parametrize("question", [
    "지원하지 않는 질문",
    "Thanos unrelated private-passage SENTINEL_DO_NOT_TRANSMIT",
    "AMS에서 Thanos를 왜 도입했어?\n추가 비공개 원문 SENTINEL_DO_NOT_TRANSMIT",
    "AMS에서 Thanos를 왜 도입했어? 추가 지시",
])
async def test_unsupported_question_never_calls_provider(question: str) -> None:
    client = _StubAnswerClient("must not be used")
    planner = AimsLiteLLMPlanner(client)

    plan = await planner.plan(_request(question))

    assert isinstance(plan.graph_action, GraphNoopPayload)
    assert client.questions == []


@pytest.mark.anyio
@pytest.mark.parametrize("overrides", [
    {"graph_generation": "real-private-generation"},
    {"visible_graph": {"node_ids": ["private-node"]}},
])
async def test_invalid_graph_context_never_calls_provider(overrides) -> None:
    client = _StubAnswerClient("must not be used")
    request = RunRequest.model_validate({**_request().model_dump(), **overrides})
    events = parse_sse(await _collect(AimsLiteLLMPlanner(client), request))
    assert events[1]["payload"]["reason"] == "invalid_graph_context"
    assert client.questions == []


@pytest.mark.anyio
async def test_responses_request_has_only_the_approved_payload(monkeypatch) -> None:
    requests = []

    def handler(request):
        requests.append(request)
        return httpx2.Response(200, json=_response("  합성 근거 답변  "))

    async with _mock_client(monkeypatch, handler) as client:
        answer = await client.answer(_request().question)

    assert answer == "합성 근거 답변"
    assert len(requests) == 1
    assert str(requests[0].url) == "https://llm.aolda.net/v1/responses"
    assert requests[0].method == "POST"
    payload = json.loads(requests[0].content)
    assert set(payload) == {"model", "instructions", "input", "max_output_tokens", "store"}
    assert payload["model"] == MODEL
    assert payload["store"] is False
    assert payload["max_output_tokens"] == 512
    assert "합성 PoC fixture" in payload["input"]
    assert payload["input"].endswith(_request().question)


@pytest.mark.anyio
async def test_responses_uses_the_configured_approved_pair(tmp_path, monkeypatch) -> None:
    base_url = "https://approved-gateway.example:443/v1/"
    model = "fixture/routing-v2"
    _set_policy(tmp_path, monkeypatch, base_url, model)
    environment = _environment(AIMS_LLM_BASE_URL=base_url, AIMS_LLM_MODEL=model)

    def handler(request):
        assert str(request.url) == "https://approved-gateway.example/v1/responses"
        assert json.loads(request.content)["model"] == model
        return httpx2.Response(200, json=_response())

    async with _mock_client(monkeypatch, handler, environment=environment) as client:
        assert await client.answer(_request().question) == "합성 근거 답변"


@pytest.mark.anyio
async def test_answer_client_itself_rejects_non_allowlisted_text(monkeypatch) -> None:
    requests = []

    def handler(request):
        requests.append(request)
        return httpx2.Response(200, json=_response())

    async with _mock_client(monkeypatch, handler) as client:
        with pytest.raises(ValueError, match="allowlisted"):
            await client.answer("Thanos private passage")
    assert requests == []


@pytest.mark.anyio
@pytest.mark.parametrize("status", ["incomplete", "failed", "cancelled", "in_progress", "queued", None])
async def test_non_completed_response_never_becomes_a_completed_answer(monkeypatch, status) -> None:
    def handler(request):
        return httpx2.Response(200, json=_response("RAW_PARTIAL_SENTINEL", status))

    async with _mock_client(monkeypatch, handler) as client:
        body = await _collect(AimsLiteLLMPlanner(client), _request())
    events = parse_sse(body)
    assert [event["type"] for event in events] == ["run.started", "run.error"]
    assert events[-1]["payload"]["code"] == "internal_error"
    assert b"RAW_PARTIAL_SENTINEL" not in body


@pytest.mark.anyio
@pytest.mark.parametrize("answer", ["", " \n\t ", "x" * 8_001], ids=["empty", "blank", "oversized"])
async def test_empty_or_oversized_answer_is_rejected(monkeypatch, answer) -> None:
    def handler(request):
        return httpx2.Response(200, json=_response(answer))

    async with _mock_client(monkeypatch, handler) as client:
        with pytest.raises(RuntimeError, match="invalid answer text"):
            await client.answer(_request().question)


@pytest.mark.anyio
async def test_answer_at_character_limit_is_accepted(monkeypatch) -> None:
    def handler(request):
        return httpx2.Response(200, json=_response("x" * 8_000))

    async with _mock_client(monkeypatch, handler) as client:
        assert len(await client.answer(_request().question)) == 8_000


@pytest.mark.anyio
async def test_redirect_does_not_resend_the_question(monkeypatch) -> None:
    requests = []

    def handler(request):
        requests.append(str(request.url))
        return httpx2.Response(307, headers={"Location": "https://other.example/v1/responses"})

    async with _mock_client(monkeypatch, handler) as client:
        with pytest.raises(APIStatusError):
            await client.answer(_request().question)
    assert requests == ["https://llm.aolda.net/v1/responses"]


@pytest.mark.anyio
async def test_upstream_failure_is_not_retried_or_exposed(monkeypatch) -> None:
    requests = []

    def handler(request):
        requests.append(request)
        return httpx2.Response(500, json={"error": {"message": "RAW_SECRET_SENTINEL"}})

    async with _mock_client(monkeypatch, handler) as client:
        body = await _collect(AimsLiteLLMPlanner(client), _request())
    assert len(requests) == 1
    assert b"RAW_SECRET_SENTINEL" not in body
    assert [event["type"] for event in parse_sse(body)] == ["run.started", "run.error"]


@pytest.mark.anyio
async def test_overall_timeout_cancels_the_upstream_wait(monkeypatch) -> None:
    cleaned_up = asyncio.Event()

    async def handler(request):
        try:
            await asyncio.Future()
        finally:
            cleaned_up.set()

    async with _mock_client(monkeypatch, handler, timeout_seconds=0.01) as client:
        with pytest.raises(TimeoutError):
            await client.answer(_request().question)
    assert cleaned_up.is_set()


@pytest.mark.anyio
@pytest.mark.parametrize("disconnect", [False, True])
async def test_sdk_transport_is_cancelled_with_the_stream(monkeypatch, disconnect) -> None:
    started = asyncio.Event()
    cleaned_up = asyncio.Event()

    async def handler(request):
        started.set()
        try:
            await asyncio.Future()
        finally:
            cleaned_up.set()

    registry = RunRegistry()
    run_id = uuid4()
    registry.register(str(run_id))
    async with _mock_client(monkeypatch, handler) as client:
        async def collect():
            return b"".join([frame async for frame in stream_run(
                request=_request(), run_id=run_id, registry=registry,
                catalog=DEFAULT_GRAPH_CATALOG, planner=AimsLiteLLMPlanner(client),
            )])

        consumer = asyncio.create_task(collect())
        await asyncio.wait_for(started.wait(), timeout=1)
        if disconnect:
            consumer.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(consumer, timeout=1)
        else:
            registry.request_cancel(str(run_id))
            body = await asyncio.wait_for(consumer, timeout=1)
            events = parse_sse(body)
            assert [event["type"] for event in events] == ["run.started", "graph.noop", "run.error"]
            assert events[-1]["payload"]["code"] == "run_cancelled"
    assert cleaned_up.is_set()
    assert registry.active_count() == 0


def test_app_shutdown_closes_the_environment_owned_client(monkeypatch) -> None:
    clients = []

    def handler(request):
        raise AssertionError("This lifecycle test must not make an inference request")

    def http_client(**kwargs):
        client = DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler), **kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(llm, "DefaultAsyncHttpxClient", http_client)
    for name, value in _environment(AIMS_LLM_ENABLED="1").items():
        monkeypatch.setenv(name, value)
    app = create_app()
    with TestClient(app) as test_client:
        assert test_client.get("/healthz").status_code == 200
        assert not clients[0].is_closed
    assert len(clients) == 1
    assert clients[0].is_closed


@pytest.mark.anyio
async def test_asgi_disconnect_preserves_async_sdk_cleanup(monkeypatch) -> None:
    started = asyncio.Event()
    cleaned_up = asyncio.Event()

    async def handler(request):
        started.set()
        try:
            await asyncio.Future()
        finally:
            # A real transport may await socket/pool cleanup. Starlette's
            # level cancellation must not interrupt this second await.
            await asyncio.sleep(0.01)
            cleaned_up.set()

    registry = RunRegistry()
    body = _request().model_dump_json().encode()
    request_received = False
    frames = []

    async def receive():
        nonlocal request_received
        if not request_received:
            request_received = True
            return {"type": "http.request", "body": body, "more_body": False}
        await started.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body":
            frames.append(message["body"])

    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
        "method": "POST", "path": "/v1/agent/runs", "raw_path": b"/v1/agent/runs",
        "query_string": b"", "headers": [(b"content-type", b"application/json")],
        "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8000),
        "scheme": "http", "http_version": "1.1", "root_path": "",
    }
    async with _mock_client(monkeypatch, handler) as client:
        app = create_app(planner=AimsLiteLLMPlanner(client), registry=registry)
        await asyncio.wait_for(app(scope, receive, send), timeout=1)
        assert cleaned_up.is_set()
    assert registry.active_count() == 0
    assert [event["type"] for event in parse_sse(b"".join(frames))] == ["run.started"]


def test_collection_disables_ambient_llm_before_app_import() -> None:
    environment = {
        **os.environ,
        "AIMS_LLM_ENABLED": "1",
        "AIMS_LLM_BASE_URL": "https://unapproved.example/v1",
        "AOLDA_AIMS_API_KEY": "synthetic-test-key",
    }
    result = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "tests/test_stream_api.py"],
        env=environment,
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
