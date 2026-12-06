"""SSE 전송·공급자·앱 종료의 경쟁을 barrier로 제어한다."""
import asyncio
import json

import anyio
import pytest

from aims_agent.app import HttpLimits, create_app
from aims_agent.knowledge import AuthContext, FakeKnowledge
from http_helpers import Exchange, RUN_PATH, WaitingKnowledge, assert_sequence, authenticate


@pytest.mark.parametrize("stop", ["cancel", "disconnect"])
def test_late_provider_result_is_tracked_after_http_run_ends(stop):
    async def scenario():
        started, release, cleaned = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class LateKnowledge(FakeKnowledge):
            async def retrieve(self, *args):
                started.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    await release.wait()
                try:
                    return await super().retrieve(*args)
                finally:
                    cleaned.set()

        app = create_app(authenticate=authenticate, knowledge=LateKnowledge())
        async with app.router.lifespan_context(app):
            exchange = Exchange(app).start()
            try:
                await asyncio.wait_for(started.wait(), 1)
                if stop == "cancel":
                    run_id = exchange.headers[b"x-aims-run-id"].decode()
                    await Exchange(app, path=f"{RUN_PATH}/{run_id}/cancel", raw=b"").start().wait()
                else:
                    exchange.disconnect()
                await exchange.wait()
                assert app.state.runs.active_count == 0
                assert app.state.provider_tasks.pending_count == 1
                before = list(exchange.events)
            finally:
                release.set()
                await asyncio.wait_for(cleaned.wait(), 1)
                await asyncio.sleep(0)
            assert app.state.provider_tasks.pending_count == 0
            assert exchange.events == before
    asyncio.run(scenario())


def test_asgi_caller_cancellation_propagates_after_cleanup():
    async def scenario():
        knowledge = WaitingKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge)
        async with app.router.lifespan_context(app):
            exchange = Exchange(app).start()
            await asyncio.wait_for(knowledge.started.wait(), 1)
            exchange.task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await exchange.wait()
            assert knowledge.cleaned.is_set()
            assert app.state.runs.active_count == 0
            assert app.state.provider_tasks.pending_count == 0
            assert [e.type for e in exchange.events] == ["run.started"]
    asyncio.run(scenario())


def test_anyio_level_cancellation_cannot_interrupt_provider_cleanup():
    async def scenario():
        knowledge = WaitingKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge)
        async with app.router.lifespan_context(app):
            exchange = Exchange(app)
            async with anyio.create_task_group() as group:
                group.start_soon(app, exchange.scope, exchange.receive, exchange.send)
                await asyncio.wait_for(knowledge.started.wait(), 1)
                group.cancel_scope.cancel()
            assert knowledge.cleaned.is_set()
            assert app.state.runs.active_count == 0
            assert app.state.provider_tasks.pending_count == 0
    asyncio.run(scenario())


def test_shutdown_stops_a_stalled_writer_within_its_cleanup_grace():
    async def scenario():
        blocked = asyncio.Event()

        async def slow_send(message):
            if b"event: run.started\n" in message.get("body", b""):
                blocked.set()
                await asyncio.Event().wait()

        knowledge = FakeKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge,
                         limits=HttpLimits(shutdown_grace_seconds=0.02, send_timeout_seconds=2))
        async with app.router.lifespan_context(app):
            exchange = Exchange(app, before_send=slow_send).start()
            await asyncio.wait_for(blocked.wait(), 1)
        with pytest.raises(asyncio.CancelledError):
            await exchange.wait()
        assert app.state.runs.active_count == 0
        assert knowledge.calls == 0
    asyncio.run(scenario())


def test_two_runs_remain_independent_when_one_is_cancelled():
    async def scenario():
        entered, release = asyncio.Queue(), asyncio.Event()

        class ConcurrentKnowledge(FakeKnowledge):
            async def retrieve(self, question, identity):
                entered.put_nowait(identity.principal)
                await release.wait()
                return await super().retrieve(question, identity)

        app = create_app(authenticate=authenticate, knowledge=ConcurrentKnowledge())
        async with app.router.lifespan_context(app):
            first = Exchange(app).start()
            second = Exchange(app, headers=[(b"x-test-user", b"other-owner")]).start()
            assert {await asyncio.wait_for(entered.get(), 1), await asyncio.wait_for(entered.get(), 1)} == {"owner", "other-owner"}
            run_id = first.headers[b"x-aims-run-id"].decode()
            await Exchange(app, path=f"{RUN_PATH}/{run_id}/cancel", raw=b"").start().wait()
            await first.wait()
            assert first.events[-1].type == "run.cancelled"
            assert not second.task.done()
            assert app.state.runs.active_count == 1
            release.set()
            await second.wait()
            assert_sequence(second)
            assert second.events[-1].payload["outcome"] == "answered"
    asyncio.run(scenario())


def test_terminal_handed_to_transport_wins_late_cancel_request():
    async def scenario():
        terminal, release = asyncio.Event(), asyncio.Event()

        async def hold_terminal(message):
            if b"event: run.completed\n" in message.get("body", b""):
                terminal.set()
                await release.wait()

        app = create_app(authenticate=authenticate)
        async with app.router.lifespan_context(app):
            exchange = Exchange(app, before_send=hold_terminal).start()
            await asyncio.wait_for(terminal.wait(), 1)
            run_id = exchange.headers[b"x-aims-run-id"].decode()
            reply = await Exchange(app, path=f"{RUN_PATH}/{run_id}/cancel", raw=b"").start().wait()
            assert reply.status == 200
            assert json.loads(reply.body)["state"] == "already_terminal"
            release.set()
            await exchange.wait()
            assert_sequence(exchange)
            assert exchange.events[-1].type == "run.completed"
    asyncio.run(scenario())


def test_cancel_during_inflight_delta_sends_invalidation_before_single_terminal():
    async def scenario():
        inflight, release = asyncio.Event(), asyncio.Event()

        async def hold_delta(message):
            if b"event: answer.delta\n" in message.get("body", b""):
                inflight.set()
                await release.wait()

        app = create_app(authenticate=authenticate)
        async with app.router.lifespan_context(app):
            exchange = Exchange(app, before_send=hold_delta).start()
            await asyncio.wait_for(inflight.wait(), 1)
            run_id = exchange.headers[b"x-aims-run-id"].decode()
            reply = await Exchange(app, path=f"{RUN_PATH}/{run_id}/cancel", raw=b"").start().wait()
            assert reply.status == 202
            release.set()
            await exchange.wait()
            assert_sequence(exchange)
            # 이미 send에 넘긴 delta는 회수할 수 없다. 이후 데이터 대신 control만 보낸다.
            assert [e.type for e in exchange.events][-3:] == ["answer.delta", "result.invalidated", "run.cancelled"]
    asyncio.run(scenario())


def test_revocation_during_lookup_is_an_sse_error_with_no_answer():
    async def scenario():
        identity = AuthContext("owner", frozenset({"synthetic-thread"}))

        async def same_identity(request):
            return identity

        knowledge = WaitingKnowledge()
        app = create_app(authenticate=same_identity, knowledge=knowledge)
        async with app.router.lifespan_context(app):
            exchange = Exchange(app).start()
            await asyncio.wait_for(knowledge.started.wait(), 1)
            identity.active = False
            knowledge.release.set()
            await exchange.wait()
            assert_sequence(exchange)
            assert [e.type for e in exchange.events] == ["run.started", "run.error"]
            assert exchange.events[-1].payload["code"] == "denied_or_unavailable"
    asyncio.run(scenario())
