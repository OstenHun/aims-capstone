"""Loopback browser-test server. Never imported by the product runtime.

The default scenario uses create_demo_app unchanged. Other scenarios inject a
delayed synthetic provider or gate the real ASGI stream; no canned SSE response.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from aims_agent.app import HttpLimits, create_app, create_demo_app
from aims_agent.knowledge import AuthContext, FakeKnowledge
from aims_agent.retrieval import RetrievalIndex
from aims_agent.runner import RunBudget
from aims_agent.server import AgentServer, mount_web


async def serve(scenario):
    identity = AuthContext("synthetic-user", frozenset({"synthetic-thread"}))

    async def authenticate(request):
        origin = request.headers.get("origin")
        if request.client.host != "127.0.0.1" or request.url.hostname != "127.0.0.1":
            return None
        if origin and urlsplit(origin).netloc != request.url.netloc:
            return None
        return identity

    class DelayedKnowledge(FakeKnowledge):
        async def retrieve(self, *args):
            if scenario == "private_runs":
                await asyncio.sleep(1.2)
            if scenario in {"lookup", "refresh"}:
                await asyncio.sleep(2)
            result = await super().retrieve(*args)
            if scenario in {"conflict", "incomplete"}:
                if scenario == "conflict":
                    result["conflicts"] = ["synthetic-conflict"]
                else:
                    result["completeness"] = "partial"
            return result

        async def graph_snapshot(self, identity):
            snapshot = await super().graph_snapshot(identity)
            # Valid graph from a different read generation. Run uses no selection,
            # so the client must independently reject the mismatched answer.
            if scenario == "stale_graph":
                snapshot = snapshot.model_copy(update={"generation": "synthetic-generation-old"})
            return snapshot

    class DelayedGateway:
        async def select(self, context):
            await asyncio.sleep(2)
            return {"evidence_ids": [context.evidence[0].evidence_id]}

    knowledge = DelayedKnowledge()
    if scenario == "long_answer":
        # Test-only long synthetic source. Keep snapshot, source resolution and SSE provenance aligned.
        evidence = knowledge._pack["graph_evidence"][0]["evidence"]
        evidence["excerpt"] *= 12
        evidence["locator"]["end"] = len(evidence["excerpt"])
        source = next(source for source in knowledge._pack["sources"]
                      if source["block_id"] == evidence["locator"]["block_id"])
        source["text"] = evidence["excerpt"]
    retrieval = RetrievalIndex.synthetic() if scenario == "retrieval" else None
    private_workspace = scenario in {"private_drafts", "private_runs", "general_chat"}
    app = create_demo_app() if scenario == "normal" or private_workspace else create_app(
        authenticate=authenticate, knowledge=knowledge, graph=knowledge, retrieval=retrieval,
        gateway=DelayedGateway() if scenario == "model" else None,
        budget=RunBudget(timeout_seconds=10), limits=HttpLimits(send_timeout_seconds=5),
    )

    class StreamGate:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            async def gated(message):
                if scope["type"] == "http" and scope["path"] == "/experimental/agent/runs":
                    if scenario == "headers" and message["type"] == "http.response.start":
                        await asyncio.sleep(1)
                    body = message.get("body", b"")
                    if b"event: answer.delta\n" in body and scenario in {"partial", "invalidated", "eof", "retrieval"}:
                        await send(message)
                        if scenario != "retrieval" or "검증하는 가상 사례" in body.decode("utf-8"):
                            await asyncio.sleep(1)
                        if scenario == "invalidated":
                            identity.active = False  # Real runner emits invalidation + denied error.
                        elif scenario == "eof":
                            await send({"type": "http.response.body", "body": b"", "more_body": False})
                            raise OSError("test connection interrupted after partial result")
                        return
                await send(message)
            await self.app(scope, receive, gated)

    if scenario in {"headers", "partial", "invalidated", "eof", "retrieval"}:
        app.add_middleware(StreamGate)
    if private_workspace:
        from aims_agent.thread_http import install_private_threads

        temporary = TemporaryDirectory()
        generator = None
        if scenario == "general_chat":
            import httpx2

            from aims_agent.chat import ChatSettings, LiteLLMChat

            base_url = "https://chat-provider.invalid/v1"
            model = "browser-test-model"
            key = "browser-test-key"
            policy = Path(temporary.name) / "approved-chat.json"
            policy.write_text(json.dumps({
                "purpose": "private-general-chat-v1", "base_url": base_url, "model": model,
            }), encoding="utf-8")
            settings = ChatSettings.from_environment({
                "AIMS_GENERATION_BASE_URL": base_url,
                "AIMS_GENERATION_MODEL": model,
                "AOLDA_AIMS_API_KEY": key,
            }, policy=policy)

            def reply(request):
                assert request.url == httpx2.URL(base_url + "/chat/completions")
                assert request.headers["authorization"] == f"Bearer {key}"
                payload = json.loads(request.content)
                assert payload["model"] == model
                assert key not in request.content.decode()
                question = payload["messages"][-1]["content"]
                return httpx2.Response(200, json={"choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": f"모의 일반 답변: {question}"},
                }]})

            generator = LiteLLMChat(settings, transport=httpx2.MockTransport(reply))
        install_private_threads(app, Path(temporary.name) / "drafts.db", os.environ["AIMS_TEST_THREAD_KEY"],
                                knowledge=knowledge, generator=generator,
                                budget=RunBudget(timeout_seconds=10) if generator is not None else None)
    mount_web(app, Path(__file__).resolve().parents[1] / "out")
    server = AgentServer(app, port=0, log_level="critical")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.setblocking(False)
        task = asyncio.create_task(server.serve(sockets=[listener]))
        while not server.started:
            await asyncio.sleep(0.01)
        print(json.dumps({"port": listener.getsockname()[1]}), flush=True)
        # The test harness closes stdin to request a graceful, bounded shutdown.
        await asyncio.to_thread(input)
        server.should_exit = True
        await task
        assert app.state.runs.active_count == 0
        assert app.state.provider_tasks.pending_count == 0
        if private_workspace:
            temporary.cleanup()
        print(json.dumps({"cleaned": True}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=["normal", "lookup", "model", "headers", "partial", "invalidated", "eof",
                                            "refresh", "stale_graph", "conflict", "incomplete", "long_answer",
                                            "private_drafts", "private_runs", "general_chat", "retrieval"])
    asyncio.run(serve(parser.parse_args().scenario))
