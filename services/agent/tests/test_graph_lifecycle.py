"""Graph reads have the same bounded provider ownership as Agent work."""
import asyncio
import json

import pytest

from aims_agent.app import HttpLimits, create_app
from aims_agent.knowledge import FakeKnowledge
from http_helpers import Exchange, authenticate


def graph_exchange(app):
    exchange = Exchange(app, path="/experimental/graph", method="GET", raw=b"")
    exchange.scope["query_string"] = b"thread_id=synthetic-thread"
    return exchange.start()


@pytest.mark.parametrize("ending", ["timeout", "disconnect", "shutdown", "caller_cancel"])
def test_late_graph_never_publishes_and_remains_owned(ending):
    async def scenario():
        started, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class SlowGraph(FakeKnowledge):
            async def graph_snapshot(self, identity):
                result = await super().graph_snapshot(identity)
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    await release.wait()  # Realistic provider that delays cancellation cleanup.
                    return result

        graph = SlowGraph()
        app = create_app(authenticate=authenticate, graph=graph,
                         limits=HttpLimits(request_timeout_seconds=0.03 if ending == "timeout" else 1))
        async with app.router.lifespan_context(app):
            exchange = graph_exchange(app)
            await asyncio.wait_for(started.wait(), 1)
            if ending == "disconnect":
                exchange.disconnect()
            elif ending == "shutdown":
                await app.state.stop_runs()
            elif ending == "caller_cancel":
                exchange.task.cancel()
            try:
                if ending == "caller_cancel":
                    with pytest.raises(asyncio.CancelledError):
                        await exchange.wait()
                else:
                    await exchange.wait()
                    assert exchange.status == 503
                    assert json.loads(exchange.body) == {"code": "graph_unavailable"}
                assert cancelled.is_set()
                assert app.state.provider_tasks.pending_count == 1
                assert b"Thanos" not in exchange.body
                before = bytes(exchange.body)
                release.set()
                await asyncio.sleep(0.02)
                assert app.state.provider_tasks.pending_count == 0
                assert exchange.body == before
            finally:
                release.set()
                await asyncio.gather(exchange.task, return_exceptions=True)
    asyncio.run(scenario())


def test_graph_uses_shared_provider_capacity_without_starting_another_call():
    async def scenario():
        started = 0
        release = asyncio.Event()

        class SlowGraph(FakeKnowledge):
            async def graph_snapshot(self, identity):
                nonlocal started
                started += 1
                await release.wait()
                return await super().graph_snapshot(identity)

        app = create_app(authenticate=authenticate, graph=SlowGraph())
        async with app.router.lifespan_context(app):
            app.state.provider_tasks.max_tasks = 1
            first = graph_exchange(app)
            while not started:
                await asyncio.sleep(0)
            second = await graph_exchange(app).wait()
            assert second.status == 503 and started == 1
            release.set()
            assert (await first.wait()).status == 200
    asyncio.run(scenario())


def test_graph_bounds_serialized_bytes_before_transmission():
    async def scenario():
        class LargeGraph(FakeKnowledge):
            async def graph_snapshot(self, identity):
                raw = (await super().graph_snapshot(identity)).model_dump()
                # Valid field/count bounds, but too many UTF-8 bytes in aggregate.
                raw["nodes"] = [{"id": f"node-{i}", "label": "가" * 100, "summary": "나" * 300,
                    "kind": "topic", "x": 0, "y": 0} for i in range(100)]
                raw["edges"] = [{"id": f"edge-{i}", "source": "node-0", "target": "node-1",
                    "type": "RELATED", "label": "다" * 100} for i in range(100)]
                raw["bindings"] = []
                return raw
        app = create_app(authenticate=authenticate, graph=LargeGraph())
        async with app.router.lifespan_context(app):
            response = await graph_exchange(app).wait()
            assert response.status == 503
            assert json.loads(response.body) == {"code": "graph_unavailable"}
    asyncio.run(scenario())
