"""실제 loopback Uvicorn 종료가 lifespan보다 먼저 실행을 취소하는지 검사한다."""
import asyncio
from http.client import HTTPResponse
from io import BytesIO
import json
import socket

import pytest

from aims_agent.app import create_app
from aims_agent.knowledge import FakeKnowledge
from aims_agent.models import Event
from aims_agent.runner import RunBudget
from aims_agent.server import AgentServer
from http_helpers import PAYLOAD, RUN_PATH, authenticate


async def request_loopback(port, *, graph=False):
    # 외부 HTTP 차단 fixture를 해제하지 않는다. 이 요청은 임시 loopback 포트만 사용한다.
    loop = asyncio.get_running_loop()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.setblocking(False)
        await loop.sock_connect(connection, ("127.0.0.1", port))
        body = json.dumps(PAYLOAD).encode()
        path = "/experimental/graph?thread_id=synthetic-thread" if graph else RUN_PATH
        method = "GET" if graph else "POST"
        headers = (
            f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode()
        await loop.sock_sendall(connection, headers + body)
        response = bytearray()
        while chunk := await loop.sock_recv(connection, 65536):
            response.extend(chunk)

    class BufferedResponse:
        def makefile(self, mode):
            return BytesIO(response)

    with HTTPResponse(BufferedResponse()) as parsed:
        parsed.begin()
        if graph:
            assert parsed.status == 503
            assert json.loads(parsed.read()) == {"code": "graph_unavailable"}
            return []
        assert parsed.status == 200
        run_id = parsed.getheader("X-AIMS-Run-ID")
        events = [Event.model_validate_json(line.removeprefix("data: "))
                  for line in parsed.read().decode().splitlines() if line.startswith("data: ")]
    assert {event.run_id for event in events} == {run_id}
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    return events


@pytest.mark.parametrize("stage", ["lookup", "model", "graph"])
@pytest.mark.parametrize("late", [False, True])
def test_uvicorn_shutdown_cancels_active_run_before_waiting_for_connections(stage, late):
    async def scenario():
        started, cancelled, release, cleaned = (asyncio.Event() for _ in range(4))

        async def wait_for_release():
            started.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancelled.set()
                if late:
                    await release.wait()
                else:
                    raise
            finally:
                cleaned.set()

        class GatedKnowledge(FakeKnowledge):
            async def graph_snapshot(self, identity):
                await wait_for_release()
                return await super().graph_snapshot(identity)

            async def retrieve(self, *args):
                if stage == "lookup":
                    await wait_for_release()
                return await super().retrieve(*args)

        class GatedGateway:
            async def select(self, context):
                await wait_for_release()
                return {"evidence_ids": [context.evidence[0].evidence_id]}

        app = create_app(authenticate=authenticate, knowledge=GatedKnowledge(),
                         graph=GatedKnowledge() if stage == "graph" else None,
                         gateway=GatedGateway() if stage == "model" else None,
                         budget=RunBudget(timeout_seconds=30))
        server = AgentServer(app, port=0, log_level="critical")
        request = None
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.setblocking(False)
            port = listener.getsockname()[1]
            serving = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(2):
                    while not server.started:
                        await asyncio.sleep(0.01)
                request = asyncio.create_task(request_loopback(port, graph=stage == "graph"))
                await asyncio.wait_for(started.wait(), 2)
                assert app.state.runs.active_count == int(stage != "graph")
                server.should_exit = True
                # wait_for는 실패 시 서버를 취소해 결함을 숨길 수 있으므로 상태만 기다린다.
                done, _ = await asyncio.wait({serving}, timeout=2)
                assert serving in done, "Server shutdown waited for the run deadline"
                serving.result()
                events = await asyncio.wait_for(request, 1)
                assert [event.type for event in events] == ([] if stage == "graph" else ["run.started", "run.cancelled"])
                assert cancelled.is_set()
                assert app.state.runs.closed
                assert app.state.runs.active_count == 0
                assert app.state.provider_tasks.pending_count == int(late)
                assert cleaned.is_set() is not late
                assert not server.server_state.tasks
            finally:
                release.set()
                server.should_exit = True
                await asyncio.wait_for(serving, 2)
                if request is not None:
                    await asyncio.wait_for(request, 2)
            await asyncio.wait_for(cleaned.wait(), 1)
            async with asyncio.timeout(1):
                while app.state.provider_tasks.pending_count:
                    await asyncio.sleep(0)
            assert app.state.provider_tasks.pending_count == 0

    asyncio.run(scenario())
