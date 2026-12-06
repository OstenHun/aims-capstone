"""Product runs with a member gateway and an injected read-only search store."""
import asyncio
from dataclasses import dataclass
import json
from threading import Event
from types import SimpleNamespace

import pytest

from aims_agent.app import create_app
from http_helpers import Exchange, RUN_PATH, assert_sequence
from test_retrieval_http import ask, new_thread

PAGE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaa001"
BLOCK = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbb001"
SECRET = "x" * 32
ORIGIN = "https://aims.example.org"
OWNER = ((b"x-aims-member-id", b"account-123"), (b"x-aims-gateway-key", SECRET.encode()))


@dataclass
class Store:
    outcome: str = "ok"

    def __post_init__(self):
        self.queries = []
        self.audiences = []
        self.started = Event()
        self.release = Event()

    def search(self, question, *, audience, page_id=None, limit=3):
        self.queries.append((question, page_id))
        self.audiences.append(audience)
        if self.outcome == "error":
            raise ConnectionError("private endpoint")
        if self.outcome == "wait":
            self.started.set()
            self.release.wait(3)
        chunk = SimpleNamespace(block_id=BLOCK, start=7, text="선정한 근거입니다.", url=f"https://www.notion.so/{PAGE}")
        return [] if self.outcome == "empty" else [SimpleNamespace(page_id=PAGE, revision="abcd", chunk=chunk)]

    def resolve(self, hit, *, audience):
        return None if self.outcome == "withdrawn" else hit


def app_for(store):
    from aims_agent.member_retrieval import member_authenticator
    return create_app(authenticate=member_authenticator(SECRET, ORIGIN), member_store=store)


def test_question_and_followup_use_live_store_and_private_paths():
    async def scenario():
        store = Store()
        app = app_for(store)
        async with app.router.lifespan_context(app):
            health = await Exchange(app, path="/healthz", method="GET").start().wait()
            assert json.loads(health.body)["retrieval_backend"] == "qdrant"
            thread = await new_thread(app, headers=OWNER)
            first = await ask(app, thread, "저장소를 무엇으로 결정했나요?", headers=OWNER).wait()
            assert_sequence(first)
            answer = first.events[2].payload
            assert answer["citations"][0]["source_id"] == f"notion:{PAGE}"
            assert answer["citations"][0]["locator"] == {"block_id": BLOCK, "start": 7, "end": 7+len("선정한 근거입니다.")}
            assert first.events[3].payload["text"] == "선정한 근거입니다."
            second = await ask(app, thread, "그 이유는?", headers=OWNER).wait()
            assert second.events[-1].payload["outcome"] == "answered"
            assert store.queries[-1][1] == PAGE and "저장소" in store.queries[-1][0]
            switched = await ask(app, thread, "배포 절차는?", headers=OWNER).wait()
            assert switched.events[-1].payload["outcome"] == "answered"
            assert store.queries[-1][1] is None
            denied = await ask(app, thread, "문서", headers=((b"x-aims-member-id", b"other"), OWNER[1])).wait()
            assert denied.status == 404
    asyncio.run(scenario())


@pytest.mark.parametrize("headers", [(), (OWNER[0],), (OWNER[1],), OWNER+(OWNER[0],),
                                     OWNER+((b"origin", b"https://foreign.example"),)])
def test_member_identity_fails_closed(headers):
    async def scenario():
        app = app_for(Store())
        async with app.router.lifespan_context(app):
            call = await Exchange(app, path="/experimental/agent/conversations", raw=b"", headers=headers).start().wait()
            assert call.status == 401
    asyncio.run(scenario())


@pytest.mark.parametrize(("outcome", "terminal", "value"),
                         [("error", "run.error", "dependency_unavailable"), ("empty", "run.completed", "abstained"),
                          ("withdrawn", "run.error", "invalid_provenance")])
def test_empty_failed_and_stale_search_are_distinct(outcome, terminal, value):
    async def scenario():
        app = app_for(Store(outcome))
        async with app.router.lifespan_context(app):
            thread = await new_thread(app, headers=OWNER)
            response = await ask(app, thread, "검색", headers=OWNER).wait()
            assert response.events[-1].type == terminal
            assert value in response.events[-1].payload.values()
            assert not app.state.conversations.records[thread].decisions
            assert all(event.type != "answer.started" for event in response.events)
    asyncio.run(scenario())


def test_cancel_during_store_search_releases_thread_and_ignores_late_response():
    async def scenario():
        store = Store("wait")
        app = app_for(store)
        async with app.router.lifespan_context(app):
            thread = await new_thread(app, headers=OWNER)
            request = ask(app, thread, "검색", headers=OWNER)
            try:
                assert await asyncio.to_thread(store.started.wait, 1)
                run_id = request.headers[b"x-aims-run-id"].decode()
                cancel = await Exchange(app, path=f"{RUN_PATH}/{run_id}/cancel", raw=b"", headers=OWNER).start().wait()
                assert cancel.status == 202
                await request.wait()
                assert request.events[-1].type == "run.cancelled"
                assert not app.state.conversations.records[thread].decisions
            finally:
                store.release.set()
    asyncio.run(scenario())
