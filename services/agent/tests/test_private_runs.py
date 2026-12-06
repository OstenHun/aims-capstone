"""Server ownership, atomic terminal writes and restore through the real local profile."""
import asyncio
from hashlib import sha256
from secrets import token_hex
import sqlite3
from threading import Event
from uuid import uuid4

import httpx2
import pytest

from aims_agent.app import create_demo_app
from aims_agent.knowledge import FakeKnowledge
from aims_agent.private_run_store import PRODUCT_PROTOCOL, RunStore
from aims_agent.private_threads import ThreadError
from aims_agent.thread_http import install_private_threads


class ControlledFixture(FakeKnowledge):
    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.principals = []

    async def retrieve(self, question, identity):
        self.principals.append(identity.principal)
        self.started.set()
        await self.release.wait()
        return await super().retrieve(question, identity)


def test_run_lifetime_and_idempotency(tmp_path):
    async def scenario():
        key = token_hex(32)
        fixture = ControlledFixture()
        app = create_demo_app()
        path = tmp_path / "conversations.db"
        install_private_threads(app, path, key, knowledge=fixture)
        transport = httpx2.ASGITransport(app=app, client=("127.0.0.1", 8080))
        threads = "/api/v1/conversations"
        runs = "/api/v1/agent/runs"
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(transport=transport, base_url="http://127.0.0.1", auth=("aims", key)) as client:
                a = (await client.post(threads, json={})).json()
                b = (await client.post(threads, json={})).json()
                body = {"protocol_version": PRODUCT_PROTOCOL, "thread_id": a["thread_id"], "question": "AMS에서 Thanos를 선택한 이유는?",
                        "client_request_id": str(uuid4()), "scope": {"mode": "all_authorized"}}
                answer_path = threads + "/" + a["thread_id"]
                first, retry = await asyncio.gather(client.post(runs, json=body), client.post(runs, json=body))
                assert first.status_code == retry.status_code == 202
                run_id = first.json()["run_id"]
                assert run_id == retry.json()["run_id"]
                await asyncio.wait_for(fixture.started.wait(), timeout=1)
                assert fixture.principals == [sha256(("aims:" + key).encode()).hexdigest()]
                active = (await client.get(answer_path)).json()
                assert active["active_run"]["run_id"] == run_id
                assert active["messages"][0]["save_state"] == "pending"
                assert (await client.post(runs, json={**body, "question": "다른 질문"})).json()["code"] == "request_conflict"
                assert (await client.post(runs, json={**body, "client_request_id": str(uuid4())})).json()["code"] == "run_in_progress"
                for invalid in ({"client_request_id": "invalid"}, {"scope": {"mode": "projects", "project_ids": ["p"]}},
                                {"graph_context": {}}, {"protocol_version": "aims.agent.synthetic.v0"}):
                    assert (await client.post(runs, json={**body, **invalid})).status_code == 422
                assert (await client.get(threads + "/" + b["thread_id"])).json()["messages"] == []
                archived = await client.patch(answer_path, json={"status": "archived"}, headers={"if-match": first_revision(a)})
                assert archived.status_code == 200
            fixture.release.set()
            job = app.state.private_worker.jobs[run_id]
            await asyncio.wait_for(job.task, 2)
            async with httpx2.AsyncClient(transport=transport, base_url="http://127.0.0.1", auth=("aims", key)) as client:
                saved = (await client.get(answer_path)).json()
                assert saved["active_run"] is None and saved["view_revision"] == a["view_revision"]
                assert saved["messages_revision"] != active["messages_revision"]
                message, = saved["messages"]
                assert message["state"] == "completed" and message["save_state"] == "saved"
                assert message["answer"]["citations"][0]["verification"] == "verified"
                assert "Thanos" in message["answer"]["parts"][0]
                run_path = runs + "/" + run_id
                status = (await client.get(run_path)).json()
                assert status["answer"] == message["answer"] and status["stream_phase"] == "terminal"
                assert status["graph_noop"]["reason_code"] == "manual_navigation"
                assert (await client.post(runs, json=body)).json()["state"] == "completed"
                assert (await client.post(run_path + "/cancel", json={"scope": "run"})).json()["state"] == "already_terminal"
                assert (await client.post(runs, json={**body, "client_request_id": str(uuid4())})).json()["code"] == "conversation_archived"
                assert (await client.get(run_path, auth=("aims", "invalid"))).status_code == 401
                assert len(fixture.principals) == 1
        assert RunStore(path).snapshot(fixture.principals[0], a["thread_id"])["messages"] == saved["messages"]
    asyncio.run(scenario())


def test_shutdown_saves_already_validated_answer(tmp_path, monkeypatch):
    from aims_agent import private_run_worker
    from aims_agent.models import RunRequest
    from aims_agent.provider_tasks import ProviderTasks

    async def scenario():
        validated = asyncio.Event()
        release = asyncio.Event()
        original = private_run_worker.validated_result

        async def hold_result(events):
            result = await original(events)
            validated.set()
            await release.wait()
            return result

        monkeypatch.setattr(private_run_worker, "validated_result", hold_result)
        store = RunStore(tmp_path / "stop.db")
        thread_id = store.create("owner", "완료 시점")["thread_id"]
        request = RunRequest(thread_id=thread_id, question="AMS에서 Thanos를 선택한 이유는?")
        worker = private_run_worker.PrivateRunWorker(store, FakeKnowledge())
        async with ProviderTasks() as providers:
            await worker.start(providers)
            handle = await worker.submit("owner", str(uuid4()), request)
            await asyncio.wait_for(validated.wait(), timeout=2)
            stopping = asyncio.create_task(worker.stop())
            await worker.jobs[handle["run_id"]].cancel.wait()
            release.set()
            await stopping
        result = store.status("owner", handle["run_id"])
        assert result["state"] == "completed" and result["save_state"] == "saved"
    asyncio.run(scenario())


def first_revision(thread):
    return '"' + thread["metadata_revision"] + '"'


def test_late_writes_cancellation_and_recovery(tmp_path):
    store = RunStore(tmp_path / "private.db")
    thread = store.create("owner", "A")
    thread_id = thread["thread_id"]
    def accept():
        return store.accept("owner", thread_id, str(uuid4()), "질문")[0]["run_id"]
    cancelled = accept()
    with pytest.raises(ThreadError, match="resource_unavailable"):
        store.cancel("other", cancelled)
    with pytest.raises(ThreadError, match="resource_unavailable"):
        store.status("other", cancelled)
    assert store.cancel("owner", cancelled) == "cancel_requested"
    revision = store.snapshot("owner", thread_id)["messages_revision"]
    assert store.cancel("owner", cancelled) == "cancel_requested"
    assert store.snapshot("owner", thread_id)["messages_revision"] == revision
    store.finish("owner", cancelled, "completed", answer={"late": True})
    assert store.status("owner", cancelled)["state"] == "cancelled"
    interrupted = accept()
    store.recover()
    assert store.status("owner", interrupted)["error"]["code"] == "interrupted"
    page = store.snapshot("owner", thread_id, 1)
    next_page = store.snapshot("owner", thread_id, 1, page["next_cursor"])
    assert next_page["messages"][0]["run_id"] == interrupted and next_page["view_state"] is None
    late = accept()
    with pytest.raises(ThreadError, match="cursor_expired"):
        store.snapshot("owner", thread_id, 1, page["next_cursor"])
    store.edit("owner", thread_id, first_revision(thread), None)
    with pytest.raises(ThreadError, match="resource_unavailable"):
        store.finish("owner", late, "completed", answer={"late": True})
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT COUNT(*) FROM private_runs").fetchone()[0] == 0


def test_admission_consumes_only_submitted_draft(tmp_path):
    store = RunStore(tmp_path / "draft.db")
    thread = store.create("owner", "A")
    thread_id = thread["thread_id"]
    first_match = '"' + thread["view_revision"] + '"'
    saved = store.save("owner", thread_id, first_match, " \ufeff 질문  \ufeff")
    current_match = '"' + saved["view_revision"] + '"'
    request_id = str(uuid4())
    with pytest.raises(ThreadError, match="view_revision_conflict"):
        store.accept("owner", thread_id, request_id, "질문", first_match)
    with pytest.raises(ThreadError, match="view_revision_conflict"):
        store.accept("owner", thread_id, request_id, "다른 질문", current_match)
    assert store.snapshot("owner", thread_id)["messages"] == []
    handle, created = store.accept("owner", thread_id, request_id, "질문", current_match)
    opened = store.snapshot("owner", thread_id)
    assert created and opened["view_state"]["draft"] == "" and len(opened["messages"]) == 1
    store.save("owner", thread_id, '"' + opened["view_revision"] + '"', "새 초안")
    assert store.accept("owner", thread_id, request_id, "질문", current_match) == (handle, False)
    assert store.snapshot("owner", thread_id)["view_state"]["draft"] == "새 초안"


def test_worker_cleanup_and_storage_failures(tmp_path, monkeypatch):
    from aims_agent.models import RunRequest
    from aims_agent.private_run_worker import PrivateRunWorker
    from aims_agent.provider_tasks import ProviderTasks

    async def scenario():
        store = RunStore(tmp_path / "lifecycle.db")
        thread = store.create("owner", "삭제")
        thread_id = thread["thread_id"]
        fixture = ControlledFixture()
        worker = PrivateRunWorker(store, fixture)
        providers = ProviderTasks()
        await worker.start(providers)
        competing = PrivateRunWorker(store, fixture)
        with pytest.raises(sqlite3.OperationalError):
            await competing.start(providers)
        accepted = Event()
        release = Event()
        original = store.accept

        def held_accept(*args):
            result = original(*args)
            accepted.set()
            assert release.wait(timeout=5)
            return result

        monkeypatch.setattr(store, "accept", held_accept)
        request = RunRequest(thread_id=thread_id, question="삭제 중인 질문")
        submission = asyncio.create_task(worker.submit("owner", str(uuid4()), request))
        assert await asyncio.to_thread(accepted.wait, 2)
        removal = asyncio.create_task(worker.delete("owner", thread_id, first_revision(thread)))
        await asyncio.sleep(0)
        assert not removal.done()
        release.set()
        await submission
        await removal
        await asyncio.wait_for(asyncio.gather(*(job.task for job in list(worker.jobs.values()))), 1)
        assert not worker.jobs and not fixture.release.is_set() and not fixture.calls

        stable = store.create("owner", "보존")
        request = RunRequest(thread_id=stable["thread_id"], question="AMS에서 Thanos를 선택한 이유는?")
        fixture.release.set()
        finish = store.finish
        calls = []

        def first_busy(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise ThreadError(503, "persistence_unavailable")
            return finish(*args, **kwargs)

        monkeypatch.setattr(store, "finish", first_busy)
        handle = await worker.submit("owner", str(uuid4()), request)
        await worker.jobs[handle["run_id"]].task
        assert len(calls) == 2 and store.status("owner", handle["run_id"])["state"] == "completed"

        def storage_down(*args, **kwargs):
            raise RuntimeError("test storage error")

        monkeypatch.setattr(store, "finish", storage_down)
        failed = await worker.submit("owner", str(uuid4()), request)
        await asyncio.wait_for(worker.jobs[failed["run_id"]].task, 2)
        with pytest.raises(ThreadError, match="persistence_unavailable"):
            await worker.reconcile("owner")
        monkeypatch.setattr(store, "finish", finish)
        await worker.reconcile("owner")
        assert store.status("owner", failed["run_id"])["save_state"] == "failed"
        fixture.release.clear()
        last = await worker.submit("owner", str(uuid4()), request)
        await asyncio.wait_for(worker.stop(), 2)
        assert store.status("owner", last["run_id"])["state"] == "interrupted"
        await competing.start(providers)
        await competing.stop()
        await providers.aclose()
    asyncio.run(scenario())
