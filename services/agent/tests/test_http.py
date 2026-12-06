"""HTTP 입력·소유자 취소·실제 ASGI 프레임 전송과 종료를 검사한다."""
import asyncio
import json

import pytest

from aims_agent.app import HttpLimits, create_app, create_demo_app
from aims_agent.knowledge import AuthContext, FakeKnowledge
from aims_agent.runner import RunBudget
from http_helpers import Exchange, PAYLOAD, RUN_PATH, WaitingKnowledge, assert_sequence, authenticate


@pytest.mark.parametrize("question,types", [
    (PAYLOAD["question"], ["run.started", "graph.noop", "answer.started", "answer.delta", "answer.completed", "run.completed"]),
    ("없는 질문", ["run.started", "graph.noop", "run.completed"]),
])
def test_http_matches_cli_wire_with_server_id_and_cache_headers(question, types):
    async def scenario():
        app = create_app(authenticate=authenticate)
        async with app.router.lifespan_context(app):
            exchange = await Exchange(app, payload={**PAYLOAD, "question": question}).start().wait()
            assert exchange.status == 200
            assert exchange.headers[b"content-type"] == b"text/event-stream; charset=utf-8"
            assert exchange.headers[b"cache-control"] == b"no-store, no-transform"
            assert exchange.headers[b"x-accel-buffering"] == b"no"
            assert_sequence(exchange)
            assert [e.type for e in exchange.events] == types
            assert app.state.runs.active_count == 0
            assert app.state.runs.finished_count == 1
            assert app.state.provider_tasks.pending_count == 0
            assert "test-only-do-not-publish" not in exchange.body.decode()
    asyncio.run(scenario())


@pytest.mark.parametrize("payload", [
    {**PAYLOAD, "question": ""}, {**PAYLOAD, "question": "x" * 1001},
    {**PAYLOAD, "question": 10}, {**PAYLOAD, "protocol_version": "aims.agent.v1"},
    {**PAYLOAD, "run_id": "client-chosen"}, {**PAYLOAD, "role": "admin"},
    {**PAYLOAD, "model": "other"}, {**PAYLOAD, "thread_id": "invalid thread"},
])
def test_invalid_request_fails_before_sse_or_provider_work(payload):
    async def scenario():
        knowledge = FakeKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge)
        async with app.router.lifespan_context(app):
            exchange = await Exchange(app, payload=payload).start().wait()
            assert exchange.status == 422
            assert json.loads(exchange.body) == {"code": "invalid_request"}
            assert b"x-aims-run-id" not in exchange.headers
            assert knowledge.calls == 0
            assert app.state.runs.active_count == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("failure,expected", [("missing", 401), ("anonymous", 401), ("denied", 404), ("exception", 503), ("timeout", 503)])
def test_authentication_fails_closed_and_never_leaks_request_or_exception(failure, expected):
    async def check(request):
        if failure == "exception":
            raise RuntimeError("test-only-do-not-publish")
        if failure == "timeout":
            await asyncio.Event().wait()
        if failure == "denied":
            return AuthContext("owner", frozenset({"other-thread"}))
        return None

    async def scenario():
        knowledge = FakeKnowledge()
        app = create_app(authenticate=None if failure == "missing" else check, knowledge=knowledge,
                         limits=HttpLimits(request_timeout_seconds=0.03))
        async with app.router.lifespan_context(app):
            exchange = await Exchange(app).start().wait()
            assert exchange.status == expected
            assert b"test-only-do-not-publish" not in exchange.body
            assert b"x-aims-run-id" not in exchange.headers
            assert knowledge.calls == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("kind,expected,code", [
    ("json", 422, "invalid_request"), ("size", 413, "request_too_large"),
    ("media", 415, "unsupported_media_type"), ("slow", 408, "request_timeout"),
    ("replay", 409, "replay_not_supported"),
])
def test_body_and_replay_limits_apply_before_run_registration(kind, expected, code):
    async def scenario():
        knowledge = FakeKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge, limits=HttpLimits(request_timeout_seconds=0.03))
        async with app.router.lifespan_context(app):
            exchange = Exchange(app, raw=b"{" if kind == "json" else None, body_complete=kind != "slow")
            if kind == "size":
                exchange.incoming = asyncio.Queue()
                exchange.incoming.put_nowait({"type": "http.request", "body": b"x" * 4000, "more_body": True})
                exchange.incoming.put_nowait({"type": "http.request", "body": b"x" * 4200, "more_body": False})
            if kind == "media":
                exchange.scope["headers"] = [(b"content-type", b"text/plain")]
            if kind == "replay":
                exchange.scope["headers"].append((b"last-event-id", b"1"))
            await exchange.start().wait()
            assert exchange.status == expected
            assert json.loads(exchange.body) == {"code": code}
            assert app.state.runs.active_count == 0
            assert knowledge.calls == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("spec", ["2.0", "2.4"])
def test_headers_arrive_during_lookup_and_owner_can_cancel_without_buffering(spec):
    async def scenario():
        knowledge = WaitingKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge)
        async with app.router.lifespan_context(app):
            exchange = Exchange(app, spec=spec).start()
            await asyncio.wait_for(exchange.headers_ready.wait(), 1)
            assert (await exchange.next_event()).type == "run.started"
            await asyncio.wait_for(knowledge.started.wait(), 1)
            assert not exchange.task.done()
            run_id = exchange.headers[b"x-aims-run-id"].decode()
            cancellation = await Exchange(app, path=f"{RUN_PATH}/{run_id}/cancel", raw=b"").start().wait()
            assert cancellation.status == 202
            assert json.loads(cancellation.body) == {"run_id": run_id, "scope": "run", "state": "cancel_requested"}
            await exchange.wait()
            assert_sequence(exchange)
            assert [e.type for e in exchange.events] == ["run.started", "run.cancelled"]
            assert knowledge.cleaned.is_set()
            assert app.state.runs.active_count == 0
            assert app.state.provider_tasks.pending_count == 0
            repeated = await Exchange(app, path=f"{RUN_PATH}/{run_id}/cancel", raw=b"").start().wait()
            assert repeated.status == 200
            assert json.loads(repeated.body)["state"] == "already_terminal"
    asyncio.run(scenario())


def test_other_user_and_unknown_run_have_identical_cancel_responses():
    async def scenario():
        knowledge = WaitingKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge)
        async with app.router.lifespan_context(app):
            exchange = Exchange(app).start()
            await asyncio.wait_for(knowledge.started.wait(), 1)
            run_id = exchange.headers[b"x-aims-run-id"].decode()
            foreign = await Exchange(app, path=f"{RUN_PATH}/{run_id}/cancel", raw=b"",
                                     headers=[(b"x-test-user", b"intruder")]).start().wait()
            missing = await Exchange(app, path=f"{RUN_PATH}/unknown/cancel", raw=b"").start().wait()
            assert foreign.status == missing.status == 404
            assert foreign.body == missing.body
            assert not exchange.task.done()
            assert not knowledge.cleaned.is_set()
            await Exchange(app, path=f"{RUN_PATH}/{run_id}/cancel", payload={"scope": "run"}).start().wait()
            await exchange.wait()
    asyncio.run(scenario())


@pytest.mark.parametrize("payload", [{"scope": "graph"}, {"scope": "run", "role": "admin"}])
def test_unsupported_cancel_scope_and_extra_fields_do_not_cancel(payload):
    async def scenario():
        knowledge = WaitingKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge)
        async with app.router.lifespan_context(app):
            exchange = Exchange(app).start()
            await asyncio.wait_for(knowledge.started.wait(), 1)
            run_id = exchange.headers[b"x-aims-run-id"].decode()
            bad = await Exchange(app, path=f"{RUN_PATH}/{run_id}/cancel", payload=payload).start().wait()
            assert bad.status == 422
            assert not exchange.task.done()
            exchange.disconnect()
            await exchange.wait()
    asyncio.run(scenario())


@pytest.mark.parametrize("spec", ["2.0", "2.4"])
def test_disconnect_cancels_lookup_before_a_second_write_and_releases_run(spec):
    async def scenario():
        knowledge = WaitingKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge)
        async with app.router.lifespan_context(app):
            exchange = Exchange(app, spec=spec).start()
            await asyncio.wait_for(knowledge.started.wait(), 1)
            exchange.disconnect()
            await exchange.wait()
            assert knowledge.cleaned.is_set()
            assert [e.type for e in exchange.events] == ["run.started"]
            assert app.state.runs.active_count == 0
            assert app.state.provider_tasks.pending_count == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("where", ["headers", "run.started", "answer.delta", "end"])
def test_stalled_send_is_bounded_without_synthetic_terminal(where):
    async def before_send(message):
        matches = (where == "headers" and message["type"] == "http.response.start") or (
            where == "end" and message.get("more_body") is False
        ) or (where not in {"headers", "end"} and f"event: {where}\n".encode() in message.get("body", b""))
        if matches:
            await asyncio.Event().wait()

    async def scenario():
        app = create_app(authenticate=authenticate, limits=HttpLimits(send_timeout_seconds=0.03))
        async with app.router.lifespan_context(app):
            exchange = await Exchange(app, before_send=before_send).start().wait()
            assert app.state.runs.active_count == 0
            assert app.state.provider_tasks.pending_count == 0
            if where != "end":
                assert not any(e.type in {"run.completed", "run.error", "run.cancelled"} for e in exchange.events)
    asyncio.run(scenario())


def test_send_failure_drops_stream_without_echoing_transport_exception():
    async def fail(message):
        if b"event: answer.delta\n" in message.get("body", b""):
            raise OSError("test-only-do-not-publish")

    async def scenario():
        app = create_app(authenticate=authenticate)
        async with app.router.lifespan_context(app):
            exchange = await Exchange(app, before_send=fail).start().wait()
            assert app.state.runs.active_count == 0
            assert b"test-only-do-not-publish" not in exchange.body
            assert [e.type for e in exchange.events] == ["run.started", "graph.noop", "answer.started"]
    asyncio.run(scenario())


@pytest.mark.parametrize("failure,code", [("exception", "dependency_unavailable"), ("timeout", "timeout"), ("bad_candidate", "invalid_model_output")])
def test_gateway_errors_are_sanitized_sse_errors_after_headers(failure, code):
    class Gateway:
        async def select(self, context):
            if failure == "exception":
                raise RuntimeError("test-only-do-not-publish")
            if failure == "timeout":
                await asyncio.Event().wait()
            return {"evidence_ids": ["test-only-do-not-publish"]}

    async def scenario():
        app = create_app(authenticate=authenticate, gateway=Gateway(), budget=RunBudget(timeout_seconds=0.04))
        async with app.router.lifespan_context(app):
            exchange = await Exchange(app).start().wait()
            assert exchange.status == 200
            assert_sequence(exchange)
            assert [e.type for e in exchange.events] == ["run.started", "run.error"]
            assert exchange.events[-1].payload["code"] == code
            assert b"test-only-do-not-publish" not in exchange.body
    asyncio.run(scenario())


def test_run_limit_is_checked_before_sse_and_capacity_returns_after_disconnect():
    async def scenario():
        knowledge = WaitingKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge, limits=HttpLimits(max_active_runs=1))
        async with app.router.lifespan_context(app):
            first = Exchange(app).start()
            await asyncio.wait_for(knowledge.started.wait(), 1)
            rejected = await Exchange(app).start().wait()
            assert rejected.status == 429
            assert b"x-aims-run-id" not in rejected.headers
            assert app.state.runs.active_count == 1
            first.disconnect()
            await first.wait()
            knowledge.release.set()
            second = await Exchange(app).start().wait()
            assert second.status == 200
            assert_sequence(second)
    asyncio.run(scenario())


def test_shutdown_cancels_active_run_and_rejects_new_runs():
    async def scenario():
        knowledge = WaitingKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge)
        async with app.router.lifespan_context(app):
            exchange = Exchange(app).start()
            await asyncio.wait_for(knowledge.started.wait(), 1)
        await exchange.wait()
        assert_sequence(exchange)
        assert exchange.events[-1].type == "run.cancelled"
        assert knowledge.cleaned.is_set()
        assert app.state.runs.active_count == 0
        rejected = await Exchange(app).start().wait()
        assert rejected.status == 503
    asyncio.run(scenario())


def test_local_demo_is_explicit_loopback_only_and_ignores_user_role_headers():
    async def scenario():
        app = create_demo_app()
        async with app.router.lifespan_context(app):
            allowed = await Exchange(app).start().wait()
            assert allowed.status == 200
            for change in ("peer", "host", "origin"):
                exchange = Exchange(app, headers=[(b"role", b"admin")])
                if change == "peer":
                    exchange.scope["client"] = ("192.0.2.10", 40000)
                elif change == "host":
                    exchange.scope["headers"] = [(b"host", b"example.com"), (b"content-type", b"application/json")]
                else:
                    exchange.scope["headers"].append((b"origin", b"https://example.com"))
                await exchange.start().wait()
                assert exchange.status == 401
    asyncio.run(scenario())
