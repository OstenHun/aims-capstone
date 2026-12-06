"""실제 HTTP adapter의 요청·응답·취소를 메모리 transport로 검증한다."""
import asyncio
from dataclasses import replace
from importlib.resources import files
import json

import httpx2
import pytest

from aims_agent import aolda_gateway
from aims_agent.aolda_gateway import (
    AoldaGateway, AoldaSettings, GatewayConfigurationError,
)
from aims_agent.answers import AnswerEvidence, AnswerInput, GatewayFailure
from aims_agent.knowledge import AuthContext, FakeKnowledge
from aims_agent.models import RunRequest
from aims_agent.provider_tasks import ProviderTasks
from aims_agent.runner import run_agent

KEY = "test-only-do-not-publish"
BASE_URL = "https://llm.aolda.net/v1"
MODEL = "aolda/aolda-routing-v1"


def environment(**overrides):
    return {
        "AOLDA_AIMS_API_KEY": KEY,
        "AIMS_LLM_BASE_URL": BASE_URL,
        "AIMS_LLM_MODEL": MODEL,
        **overrides,
    }


def context():
    pack = json.loads(files("aims_agent").joinpath("fixtures/synthetic.json").read_text(encoding="utf-8"))
    return AnswerInput(question=pack["questions"][0], evidence=tuple(
        AnswerEvidence(evidence_id=e["evidence_id"], excerpt=e["excerpt"])
        for e in pack["bundle"]["evidence"]
    ))


def response_body():
    return {
        "status": "completed", "error": None, "incomplete_details": None,
        "output": [{
            "type": "message", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": '{"evidence_ids":["synthetic-evidence-goal"]}'}],
        }],
    }


async def invoke(handler, *, request=None, settings=None):
    gateway = AoldaGateway(settings or AoldaSettings.from_environment(environment()),
                           transport=httpx2.MockTransport(handler))
    try:
        return await gateway.select(request or context())
    finally:
        await gateway.aclose()
        assert gateway._client.is_closed


def test_real_adapter_and_runner_publish_only_verified_quote_after_one_bounded_http_request():
    requests = []

    def handler(request):
        requests.append(request)
        assert request.method == "POST"
        assert str(request.url) == BASE_URL + "/responses"
        assert request.headers["authorization"] == "Bearer " + KEY
        body = json.loads(request.content)
        assert body["model"] == MODEL
        assert body["store"] is False
        assert body["max_output_tokens"] == 512
        assert json.loads(body["input"]) == context().model_dump(mode="json")
        assert not ({"tools", "previous_response_id", "background"} & body.keys())
        assert not any(value in request.content.decode() for value in [KEY, "synthetic-user", "synthetic-thread"])
        return httpx2.Response(200, json=response_body())

    async def scenario():
        gateway = AoldaGateway(AoldaSettings.from_environment(environment()),
                               transport=httpx2.MockTransport(handler))
        try:
            async with ProviderTasks() as owner:
                events = [e async for e in run_agent(
                    RunRequest(thread_id="synthetic-thread", question=context().question),
                    AuthContext("synthetic-user", frozenset({"synthetic-thread"})),
                    FakeKnowledge(), provider_tasks=owner, gateway=gateway,
                )]
                assert owner.pending_count == 0
            assert [e.type for e in events] == [
                "run.started", "graph.noop", "answer.started", "answer.delta", "answer.completed", "run.completed",
            ]
            assert events[3].payload["text"] == "합성 문서의 발췌: " + context().evidence[0].excerpt
            assert KEY not in "".join(e.to_sse() for e in events)
        finally:
            await gateway.aclose()
    asyncio.run(scenario())
    assert len(requests) == 1


def test_request_uses_the_configured_approved_target(tmp_path, monkeypatch):
    base_url = "https://approved-gateway.example/v1"
    model = "fixture/routing-v2"
    policy = tmp_path / "policy"
    policy.mkdir()
    (policy / "aolda-responses.json").write_text(
        json.dumps({"base_url": base_url, "model": model}), encoding="utf-8",
    )
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    fixture = files("aims_agent").joinpath("fixtures/synthetic.json").read_bytes()
    (fixtures / "synthetic.json").write_bytes(fixture)
    monkeypatch.setattr(aolda_gateway, "files", lambda _package: tmp_path)
    settings = AoldaSettings.from_environment(environment(
        AIMS_LLM_BASE_URL=base_url + "/", AIMS_LLM_MODEL=model,
    ))

    def handler(request):
        assert str(request.url) == base_url + "/responses"
        assert json.loads(request.content)["model"] == model
        return httpx2.Response(200, json=response_body())

    assert asyncio.run(invoke(handler, settings=settings)) == {"evidence_ids": ["synthetic-evidence-goal"]}


def test_missing_approval_policy_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(aolda_gateway, "files", lambda _package: tmp_path)
    with pytest.raises(GatewayConfigurationError, match="Could not load the approved AOLDA gateway"):
        AoldaSettings.from_environment(environment())


def test_policy_cannot_allow_plain_http(tmp_path, monkeypatch):
    base_url = "http://approved-gateway.example/v1"
    policy = tmp_path / "policy"
    policy.mkdir()
    (policy / "aolda-responses.json").write_text(
        json.dumps({"base_url": base_url, "model": MODEL}), encoding="utf-8",
    )
    monkeypatch.setattr(aolda_gateway, "files", lambda _package: tmp_path)

    with pytest.raises(GatewayConfigurationError, match="must be an HTTPS /v1 inference base URL"):
        AoldaSettings.from_environment(environment(AIMS_LLM_BASE_URL=base_url))


@pytest.mark.parametrize("mutation", [
    "incomplete", "failed", "error", "incomplete_details", "missing_status", "tool_call",
    "refusal", "empty", "invalid_json", "extra_message", "unfinished_message", "oversize_text", "null_content",
])
def test_bad_responses_are_rejected_without_publishing_raw_text(mutation):
    body = response_body()
    message = body["output"][0]
    if mutation in {"incomplete", "failed"}:
        body["status"] = mutation
    elif mutation == "error":
        body["error"] = {"message": KEY}
    elif mutation == "incomplete_details":
        body["incomplete_details"] = {"reason": "max_output_tokens"}
    elif mutation == "missing_status":
        del body["status"]
    elif mutation == "tool_call":
        body["output"] = [{"type": "function_call", "name": "delete_document", "arguments": KEY}]
    elif mutation == "refusal":
        message["content"] = [{"type": "refusal", "refusal": KEY}]
    elif mutation == "extra_message":
        body["output"].append(message.copy())
    elif mutation == "unfinished_message":
        message["status"] = "incomplete"
    elif mutation == "null_content":
        message["content"] = None
    else:
        message["content"][0]["text"] = {
            "empty": "", "invalid_json": KEY, "oversize_text": "x" * 2001,
        }[mutation]
    with pytest.raises(GatewayFailure) as failure:
        asyncio.run(invoke(lambda request: httpx2.Response(200, json=body)))
    assert failure.value.code == "invalid_model_output"
    assert KEY not in str(failure.value)


@pytest.mark.parametrize("status", [302, 307, 401, 403, 429, 500])
def test_http_errors_have_no_retry_redirect_or_private_error_text(status):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx2.Response(status, headers={"Location": "https://example.com/private"}, text=KEY)

    with pytest.raises(GatewayFailure) as failure:
        asyncio.run(invoke(handler))
    assert calls == [BASE_URL + "/responses"]
    assert failure.value.code == "dependency_unavailable"
    assert KEY not in str(failure.value)


def test_response_body_is_bounded_and_stream_is_closed():
    class LargeStream(httpx2.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b"x" * 32768
            yield b"x" * 32769

        async def aclose(self):
            self.closed = True

    stream = LargeStream()
    with pytest.raises(GatewayFailure) as failure:
        asyncio.run(invoke(lambda request: httpx2.Response(200, stream=stream)))
    assert failure.value.code == "invalid_model_output"
    assert stream.closed


@pytest.mark.parametrize("change", ["question", "excerpt", "evidence_id"])
def test_non_fixture_data_is_not_transmitted(change):
    request = context().model_dump()
    if change == "question":
        request["question"] += " private appended instruction"
    else:
        request["evidence"][0][change] = "private-data"

    def reject_request(request):
        pytest.fail("Non-fixture input must not reach the HTTP transport")

    with pytest.raises(GatewayFailure) as failure:
        asyncio.run(invoke(reject_request, request=AnswerInput.model_validate(request)))
    assert failure.value.code == "denied_or_unavailable"


@pytest.mark.parametrize("stop", ["timeout", "cancel"])
def test_pending_http_request_is_cancelled_and_client_can_be_closed(stop):
    async def scenario():
        started, cleaned = asyncio.Event(), asyncio.Event()

        async def handler(request):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        settings = replace(AoldaSettings.from_environment(environment()), timeout_seconds=0.1 if stop == "timeout" else 2)
        task = asyncio.create_task(invoke(handler, settings=settings))
        await asyncio.wait_for(started.wait(), 1)
        if stop == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
        else:
            with pytest.raises(GatewayFailure) as failure:
                await asyncio.wait_for(task, 1)
            assert failure.value.code == "timeout"
        assert cleaned.is_set()
    asyncio.run(scenario())


def test_transport_timeout_is_public_timeout_without_private_details():
    def handler(request):
        raise httpx2.ReadTimeout(KEY)

    with pytest.raises(GatewayFailure) as failure:
        asyncio.run(invoke(handler))
    assert failure.value.code == "timeout"
    assert KEY not in str(failure.value)


@pytest.mark.parametrize("overrides", [
    {"AOLDA_AIMS_API_KEY": ""}, {"AOLDA_AIMS_API_KEY": "   "},
    {"AIMS_LLM_BASE_URL": "   "}, {"AIMS_LLM_MODEL": "   "},
    {"AIMS_LLM_BASE_URL": "https://example.com/v1"},
    {"AIMS_LLM_BASE_URL": "http://llm.aolda.net/v1"},
    {"AIMS_LLM_BASE_URL": "https://llm.aolda.net:444/v1"},
    {"AIMS_LLM_BASE_URL": "https://user:password@llm.aolda.net/v1"},
    {"AIMS_LLM_BASE_URL": "https://llm.aolda.net/v1?"},
    {"AIMS_LLM_BASE_URL": "https://llm.aolda.net/v1#"},
    {"AIMS_LLM_BASE_URL": "https://llm.aolda.net/manage"},
    {"AIMS_LLM_MODEL": "other"}, {"AIMS_LLM_TIMEOUT_SECONDS": "nan"},
    {"AIMS_LLM_TIMEOUT_SECONDS": "inf"}, {"AIMS_LLM_TIMEOUT_SECONDS": "0"},
    {"AIMS_LLM_TIMEOUT_SECONDS": "31"}, {"AIMS_LLM_MAX_OUTPUT_TOKENS": "0"},
    {"AIMS_LLM_MAX_OUTPUT_TOKENS": "2001"}, {"AIMS_LLM_MAX_OUTPUT_TOKENS": "invalid"},
])
def test_invalid_settings_fail_before_client_creation_without_leaking_secret(overrides):
    with pytest.raises(GatewayConfigurationError) as failure:
        AoldaSettings.from_environment(environment(**overrides))
    assert KEY not in str(failure.value)


def test_settings_do_not_display_credential():
    settings = AoldaSettings.from_environment(environment())
    assert KEY not in repr(settings)
