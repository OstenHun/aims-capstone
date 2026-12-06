import asyncio
import json
from uuid import uuid4

import httpx2
import pytest

from aims_agent.app import create_demo_app
from aims_agent.models import RunRequest
from aims_agent.private_run_store import PRODUCT_PROTOCOL, RunStore
from aims_agent.provider_tasks import ProviderTasks
from aims_agent.runner import RunBudget
from aims_agent.thread_http import install_private_threads
from aims_agent.chat import ChatSettings, ChatWorker, LiteLLMChat


CONVERSATION_KEY = "q" * 64


def completion(text="실제 모델 문장", **message):
    return {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": text, **message},
            }
        ]
    }


def chat_app(path, approved_chat, transport, timeout=1):
    policy, values = approved_chat
    app = create_demo_app()
    generator = LiteLLMChat(
        ChatSettings.from_environment(
            {**values, "AIMS_GENERATION_TIMEOUT_SECONDS": str(timeout)}, policy=policy,
        ),
        transport=transport,
    )
    install_private_threads(
        app,
        path,
        CONVERSATION_KEY,
        generator=generator,
        budget=RunBudget(timeout_seconds=timeout),
    )
    return app


async def client_for(app):
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url="http://127.0.0.1:8126",
        auth=("aims", CONVERSATION_KEY),
    )


async def submit(c, thread, question, request_id=None):
    body = {
        "protocol_version": PRODUCT_PROTOCOL,
        "thread_id": thread,
        "client_request_id": request_id or str(uuid4()),
        "question": question,
        "scope": {"mode": "all_authorized"},
        "expected_answer_mode": "general_chat",
    }
    response = await c.post("/api/v1/agent/runs", json=body)
    assert response.status_code == 202
    return response.json()["run_id"], body


async def terminal(c, run):
    for _ in range(200):
        result = (await c.get("/api/v1/agent/runs/" + run)).json()
        if result["save_state"] != "pending":
            return result
        await asyncio.sleep(0.01)
    raise AssertionError("run did not terminate")


@pytest.mark.parametrize("stop", ["cancel", "deadline"])
def test_result_ready_before_cleanup_still_obeys_later_cancel_deadline(tmp_path, stop):
    async def scenario():
        store = RunStore(tmp_path / "cleanup.db", source_revision="r1")

        class Generator:
            async def reply(self, *args):
                return "ready before cleanup"

        worker = ChatWorker(
            store, None, generator=Generator(), budget=RunBudget(timeout_seconds=0.02)
        )
        cancel = asyncio.Event()
        async with ProviderTasks() as providers:
            worker.providers = providers
            cleanup = providers.cancel_and_wait

            async def cleanup_boundary(tasks):
                await cleanup(tasks)
                if stop == "cancel":
                    cancel.set()
                else:
                    await asyncio.sleep(0.03)

            providers.cancel_and_wait = cleanup_boundary
            result = await worker.generate_result(
                "owner", RunRequest(thread_id="thread", question="hello"), "run", cancel
            )
            assert result == (
                {"state": "cancelled"}
                if stop == "cancel"
                else {"state": "error", "error": "timeout"}
            )

    asyncio.run(scenario())


def general_answer(text):
    return {
        "mode": "general_chat",
        "answer_id": "chat-fixture",
        "bundle_id": "general-chat-no-retrieval",
        "generation": "general-chat-v1",
        "claims": [],
        "citations": [],
        "parts": [text],
    }


def save_answer(store, thread, question, answer):
    row, _ = store.accept("owner", thread, str(uuid4()), question)
    store.finish("owner", row["run_id"], "completed", answer=answer)
    return row["run_id"]


def test_history_is_owned_same_thread_recent_and_bounded(tmp_path):
    store = RunStore(tmp_path / "history.db", source_revision="r1")
    thread = store.create("owner", "thread")["thread_id"]
    other = store.create("owner", "other")["thread_id"]
    for index in range(9):
        save_answer(
            store, thread, f"question-{index}", general_answer(f"answer-{index}")
        )
    for index in range(6):
        save_answer(store, thread, f"synthetic-{index}", {"parts": ["synthetic reply"]})
    save_answer(store, other, "PRIVATE OTHER THREAD", general_answer("private"))
    worker = ChatWorker(store, None)
    history = worker.history("owner", thread)
    assert len(history) == 12 and history[0]["content"] == "question-3"
    assert "PRIVATE OTHER THREAD" not in json.dumps(history)
    assert worker.history("not-owner", thread) == []
    for question in ("older long answer", "newest long answer"):
        save_answer(store, thread, question, general_answer("x" * 8000))
    history = worker.history("owner", thread)
    assert len(history) == 2 and history[0]["content"] == "newest long answer"


def test_general_chat_survives_fixture_revision_but_cited_answer_does_not(tmp_path):
    path = tmp_path / "revision.db"
    store = RunStore(path, source_revision="r1")
    thread = store.create("owner", "thread")["thread_id"]
    general = general_answer("general history")
    answers = [
        general,
        {
            "claims": [{"part_index": 0, "evidence_ids": ["e"]}],
            "citations": [{"evidence_id": "e"}],
            "parts": ["old citation"],
        },
        {**general, "citations": [{"evidence_id": "fake"}]},
        {**general, "parts": [1]},
        {**general, "parts": [" \ufeff "]},
    ]
    saved = [
        save_answer(store, thread, f"question-{index}", answer)
        for index, answer in enumerate(answers)
    ]
    corrupt = save_answer(store, thread, "corrupt row", general)
    with store.transaction(write=True) as db:
        revisions = {
            row["run_id"]: row["source_revision"]
            for row in db.execute("SELECT run_id, source_revision FROM private_runs")
        }
        assert (
            revisions[saved[0]] == general["generation"] and revisions[saved[1]] == "r1"
        )
        db.execute(
            "UPDATE private_runs SET answer = ? WHERE run_id = ?", ("{", corrupt)
        )
    reopened = RunStore(path, source_revision="r2")
    messages = reopened.snapshot("owner", thread)["messages"]
    assert (
        messages[0]["result_availability"] == "available"
        and messages[0]["answer"] == general
    )
    assert all(
        m["result_availability"] == "unavailable" and m["answer"] is None
        for m in messages[1:]
    )
    assert ChatWorker(reopened, None).history("owner", thread) == [
        {"role": "user", "content": "question-0"},
        {"role": "assistant", "content": "general history"},
    ]


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(503, text="PRIVATE_PROVIDER_ERROR"),
        httpx2.Response(302, headers={"location": "https://outside.invalid"}),
        httpx2.Response(200, content=b" " * 65537),
        httpx2.Response(200, json=completion("", tool_calls=[{"id": "tool"}])),
        httpx2.Response(200, json=completion("")),
        httpx2.Response(200, json=completion(" \ufeff ")),
        httpx2.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"role": "assistant", "content": "truncated"},
                    }
                ]
            },
        ),
        httpx2.Response(200, json=completion("x" * 8001)),
        httpx2.Response(200, json={"choices": []}),
    ],
)
def test_bad_provider_output_never_saved_as_answer(tmp_path, approved_chat, response):
    calls = []

    def respond(request):
        calls.append(request)
        return response

    async def scenario():
        app = chat_app(tmp_path / "error.db", approved_chat, httpx2.MockTransport(respond))
        async with app.router.lifespan_context(app), await client_for(app) as c:
            thread = (
                await c.post("/api/v1/conversations", json={"title": "failure"})
            ).json()["thread_id"]
            run, _ = await submit(c, thread, "일반 질문")
            result = await terminal(c, run)
            assert result["state"] == "error" and result["answer"] is None
            assert "PRIVATE_PROVIDER_ERROR" not in json.dumps(result)
        assert len(calls) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("stop", ["cancel", "timeout"])
def test_cancel_timeout_close_stream_without_late_answer(tmp_path, approved_chat, stop):
    async def scenario():
        started, closed = asyncio.Event(), asyncio.Event()

        class Stream(httpx2.AsyncByteStream):
            async def __aiter__(self):
                started.set()
                await asyncio.Event().wait()
                yield b"unreachable"

            async def aclose(self):
                closed.set()

        app = chat_app(
            tmp_path / "cancel.db",
            approved_chat,
            httpx2.MockTransport(lambda request: httpx2.Response(200, stream=Stream())),
            timeout=0.1 if stop == "timeout" else 2,
        )
        async with app.router.lifespan_context(app), await client_for(app) as c:
            thread = (
                await c.post("/api/v1/conversations", json={"title": "cancel"})
            ).json()["thread_id"]
            run, _ = await submit(c, thread, "느린 일반 질문")
            await asyncio.wait_for(started.wait(), 1)
            if stop == "cancel":
                assert (
                    await c.post(
                        "/api/v1/agent/runs/" + run + "/cancel", json={"scope": "run"}
                    )
                ).status_code == 202
            result = await terminal(c, run)
            assert result["state"] == ("cancelled" if stop == "cancel" else "error")
            assert result["answer"] is None and closed.is_set()
            if stop == "timeout":
                assert result["error"]["code"] == "timeout"

    asyncio.run(scenario())
