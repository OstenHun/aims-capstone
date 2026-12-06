"""Protect the routing state at the actual HTTP stream boundary."""
import asyncio
import json

import pytest

from aims_agent.app import create_app
from aims_agent.conversations import ConversationStore
from aims_agent.knowledge import AuthContext
from aims_agent.models import RETRIEVAL_PROTOCOL
from aims_agent.retrieval import RetrievalIndex
from http_helpers import Exchange, RUN_PATH, assert_sequence, authenticate

CONVERSATIONS = "/experimental/agent/conversations"
FIRST = "AMS에서 장기저장으로 무엇을 선택했나요?"


async def new_thread(app, **kwargs):
    response = await Exchange(app, path=CONVERSATIONS, raw=b"", **kwargs).start().wait()
    assert response.status == 201
    return json.loads(response.body)["thread_id"]


def ask(app, thread, question, **kwargs):
    return Exchange(app, payload={"protocol_version": RETRIEVAL_PROTOCOL, "thread_id": thread,
                                  "question": question}, **kwargs).start()


def test_follow_up_uses_committed_path_and_conversations_are_isolated():
    class RecordingIndex(RetrievalIndex):
        def route_and_retrieve(self, question, context, decisions):
            calls.append((question, context.latest_user_prompt, decisions))
            return super().route_and_retrieve(question, context, decisions)

    async def scenario():
        app = create_app(authenticate=authenticate, retrieval=RecordingIndex.synthetic())
        async with app.router.lifespan_context(app):
            thread = await new_thread(app)
            other = await new_thread(app)
            first = await ask(app, thread, FIRST).wait()
            assert_sequence(first)
            assert first.events[2].payload["citations"][0]["locator"]["block_id"] == "synthetic-block-retention"
            assert "Thanos" in first.events[3].payload["text"]
            denied = await ask(app, thread, "Thanos", headers=((b"x-test-user", b"other"),)).wait()
            assert denied.status == 404
            second = await ask(app, thread, "그 이유는?").wait()
            assert second.events[-1].payload["outcome"] == "answered"
            assert app.state.conversations.records[thread].decisions == ("project-ams", "retention")
            isolated = await ask(app, other, "그 이유는?").wait()
            assert isolated.events[1].payload["status"] == "no_match"
            assert calls == [(FIRST, FIRST, ()), ("그 이유는?", "그 이유는?", ("project-ams",)),
                             ("그 이유는?", "그 이유는?", ())]

    calls = []
    asyncio.run(scenario())


def test_empty_scope_and_clarification_have_distinct_outcomes():
    async def scenario():
        app = create_app(authenticate=authenticate, retrieval=RetrievalIndex.synthetic())
        async with app.router.lifespan_context(app):
            thread = await new_thread(app)
            record = app.state.conversations.records[thread]
            first = await ask(app, thread, "AMS").wait()
            assert first.events[1].payload["clarification_question"]
            assert record.decisions == ()
            answer = await ask(app, thread, "장기 보존").wait()
            assert answer.events[-1].payload["outcome"] == "answered"
            empty = await ask(app, thread, "테스트의 데이터베이스는?").wait()
            assert empty.events[1].payload == {"status": "no_results", "clarification_question": None}
            assert record.decisions == ("project-test",)
            assert not record.summary

    asyncio.run(scenario())


def test_clarification_uses_pending_scope_before_committed_history():
    async def scenario():
        app = create_app(authenticate=authenticate, retrieval=RetrievalIndex.synthetic())
        async with app.router.lifespan_context(app):
            thread = await new_thread(app)
            await ask(app, thread, FIRST).wait()
            await ask(app, thread, "테스트").wait()
            ambiguous = await ask(app, thread, "그 이유는?").wait()
            assert ambiguous.events[1].payload["status"] == "needs_clarification"
            answer = await ask(app, thread, "목표는?").wait()
            assert answer.events[2].payload["citations"][0]["locator"]["block_id"] == "synthetic-block-goal"
            await ask(app, thread, "AMS는?").wait()
            mismatched = await ask(app, thread, "목표는?").wait()
            assert mismatched.events[1].payload["status"] == "needs_clarification"
            switched = await ask(app, thread, "테스트 목표").wait()
            assert switched.events[2].payload["citations"][0]["locator"]["block_id"] == "synthetic-block-goal"
            other = await new_thread(app)
            await ask(app, other, "Thanos와 목표 중에는?").wait()
            narrowed = await ask(app, other, "AMS").wait()
            assert narrowed.events[2].payload["citations"][0]["locator"]["block_id"] == "synthetic-block-retention"
            for follow_up in ("그 이유는 무엇입니까?", "그 이유는 뭐였나요?"):
                continued = await ask(app, other, follow_up).wait()
                assert continued.events[2].payload["citations"][0]["locator"]["block_id"] == "synthetic-block-retention"
            switched_topic = await ask(app, other, "근거를 알려줘, OpenSearch에 대해서").wait()
            assert switched_topic.events[2].payload["citations"][0]["locator"]["block_id"] == "synthetic-block-search"
            await ask(app, other, "Thanos와 목표 중에는?").wait()
            explicit_reply = await ask(app, other, "AMS 검색").wait()
            assert explicit_reply.events[2].payload["citations"][0]["locator"]["block_id"] == "synthetic-block-search"
            await ask(app, other, "Thanos와 목표 중에는?").wait()
            new_question = await ask(app, other, "AMS의 데이터베이스는?").wait()
            assert new_question.events[1].payload == {"status": "no_results", "clarification_question": None}
            both = await ask(app, other, "Thanos와 프로젝트 목표를 비교해 줘").wait()
            assert both.events[1].payload["status"] == "needs_clarification"
            new_project_question = await ask(app, other, "테스트의 데이터베이스는?").wait()
            assert new_project_question.events[1].payload == {"status": "no_results", "clarification_question": None}
            choices = await ask(app, other, "AMS에서 Thanos와 OpenSearch 중에는?").wait()
            assert choices.events[1].payload["status"] == "needs_clarification"
            chosen = await ask(app, other, "Thanos").wait()
            assert chosen.events[2].payload["citations"][0]["locator"]["block_id"] == "synthetic-block-retention"
            projects = await ask(app, other, "AMS와 테스트 중에는?").wait()
            assert projects.events[1].payload["status"] == "needs_clarification"
            chosen_by_topic = await ask(app, other, "Thanos").wait()
            assert chosen_by_topic.events[2].payload["citations"][0]["locator"]["block_id"] == "synthetic-block-retention"

    asyncio.run(scenario())


def test_conversation_capacity_evicts_only_the_owners_oldest_inactive_thread(monkeypatch):
    times = iter(range(30))
    monkeypatch.setattr("aims_agent.conversations.monotonic", lambda: next(times))
    store = ConversationStore(limit=3, owner_limit=2, ttl=100)
    owner = AuthContext("demo", frozenset())
    other = AuthContext("other", frozenset())
    foreign = store.create(other)
    old = store.create(owner)
    active = store.create(owner)
    turn = store.find(owner, active).begin(FIRST, owner, owner.policy_revision)

    newest = store.create(owner)
    assert newest is not None
    assert store.find(owner, old) is None
    assert store.find(owner, active).active
    assert store.find(other, foreign)
    assert store.create(AuthContext("third", frozenset())) is None
    second_turn = store.find(owner, newest).begin(FIRST, owner, owner.policy_revision)
    assert store.create(owner) is None
    turn.close()
    second_turn.close()


@pytest.mark.parametrize("failure", ["cancel", "terminal_write_failure", "final_write_failure", "disconnect"])
def test_unfinished_turn_does_not_commit_path(failure):
    async def scenario():
        app = create_app(authenticate=authenticate, retrieval=RetrievalIndex.synthetic())
        gate = asyncio.Event()
        reached = asyncio.Event()

        async def intercept(message):
            body = message.get("body", b"")
            if failure == "terminal_write_failure" and b"event: run.completed\n" in body:
                raise OSError("simulated failed write")
            if failure == "final_write_failure" and message["type"] == "http.response.body" and not message.get("more_body"):
                raise OSError("simulated failed closing write")
            if failure in {"cancel", "disconnect"} and b"event: answer.delta\n" in body:
                reached.set()
                await gate.wait()

        async with app.router.lifespan_context(app):
            thread = await new_thread(app)
            await ask(app, thread, FIRST).wait()
            record = app.state.conversations.records[thread]
            request = ask(app, thread, "테스트 검증 목표", before_send=intercept)
            if failure in {"cancel", "disconnect"}:
                await asyncio.wait_for(reached.wait(), 1)
                assert (await ask(app, thread, "동시 질문").wait()).status == 409
                if failure == "cancel":
                    run_id = request.headers[b"x-aims-run-id"].decode()
                    path = f"{RUN_PATH}/{run_id}/cancel"
                    denied = await Exchange(app, path=path, raw=b"",
                                            headers=((b"x-test-user", b"other"),)).start().wait()
                    assert denied.status == 404
                    assert (await Exchange(app, path=path, raw=b"").start().wait()).status == 202
                    gate.set()
                else:
                    request.disconnect()
            await request.wait()
            assert record.decisions == ("project-ams",)
            assert not record.active
            if failure == "cancel":
                assert [event.type for event in request.events[-2:]] == ["result.invalidated", "run.cancelled"]
            elif failure == "final_write_failure":
                assert request.events[-1].type == "run.completed"
            else:
                assert all(event.type != "run.completed" for event in request.events)
            follow = await ask(app, thread, "그 이유는?").wait()
            assert follow.events[-1].payload["outcome"] == "answered"
            assert record.decisions == ("project-ams", "retention")

    asyncio.run(scenario())


def test_cancel_after_terminal_does_not_change_the_route_committed_at_eof():
    async def scenario():
        app = create_app(authenticate=authenticate, retrieval=RetrievalIndex.synthetic())
        closing = asyncio.Event()
        release = asyncio.Event()

        async def hold_final_write(message):
            if message["type"] == "http.response.body" and not message.get("more_body"):
                closing.set()
                await release.wait()

        async with app.router.lifespan_context(app):
            thread = await new_thread(app)
            await ask(app, thread, FIRST).wait()
            record = app.state.conversations.records[thread]
            request = ask(app, thread, "테스트 검증 목표", before_send=hold_final_write)
            await asyncio.wait_for(closing.wait(), 1)
            try:
                assert request.events[-1].type == "run.completed"
                assert record.decisions == ("project-ams",)
                run_id = request.headers[b"x-aims-run-id"].decode()
                cancelled = await Exchange(app, path=f"{RUN_PATH}/{run_id}/cancel", raw=b"").start().wait()
            finally:
                release.set()
                await request.wait()
            assert cancelled.status == 200
            assert json.loads(cancelled.body)["state"] == "already_terminal"
            assert record.decisions == ("project-test",)

    asyncio.run(scenario())


def test_revocation_during_stream_clears_committed_route_and_invalidates_output():
    async def scenario():
        from aims_agent.knowledge import AuthContext

        owner = AuthContext("owner", frozenset())

        async def identify(_request):
            return owner

        app = create_app(authenticate=identify, retrieval=RetrievalIndex.synthetic())
        async with app.router.lifespan_context(app):
            thread = await new_thread(app)
            await ask(app, thread, FIRST).wait()

            async def revoke_after_first_excerpt(message):
                if b"event: answer.delta\n" in message.get("body", b""):
                    owner.policy_revision = "synthetic-policy-revoked"

            revoked = await ask(app, thread, "테스트 검증 목표", before_send=revoke_after_first_excerpt).wait()
            assert [event.type for event in revoked.events[-2:]] == ["result.invalidated", "run.error"]
            assert revoked.events[-1].payload["code"] == "denied_or_unavailable"
            assert app.state.conversations.records[thread].decisions == ()
            follow = await ask(app, thread, "그 이유는?").wait()
            assert follow.events[-1].payload["code"] == "denied_or_unavailable"

    asyncio.run(scenario())


def test_fixture_policy_change_between_turns_denies_further_lookup():
    async def scenario():
        from aims_agent.knowledge import AuthContext

        owner = AuthContext("owner", frozenset())

        async def identify(_request):
            return owner

        app = create_app(authenticate=identify, retrieval=RetrievalIndex.synthetic())
        async with app.router.lifespan_context(app):
            thread = await new_thread(app)
            await ask(app, thread, FIRST).wait()
            owner.policy_revision = "synthetic-policy-revoked"
            follow = await ask(app, thread, "그 이유는?").wait()
            assert follow.events[-1].payload["code"] == "denied_or_unavailable"
            assert not app.state.conversations.records[thread].decisions

    asyncio.run(scenario())


def test_policy_revoked_after_completed_frame_blocks_clean_eof():
    async def scenario():
        from aims_agent.knowledge import AuthContext

        owner = AuthContext("owner", frozenset())

        async def identify(_request):
            return owner

        async def revoke_on_terminal(message):
            if b"event: run.completed\n" in message.get("body", b""):
                owner.policy_revision = "synthetic-policy-revoked"

        app = create_app(authenticate=identify, retrieval=RetrievalIndex.synthetic())
        async with app.router.lifespan_context(app):
            thread = await new_thread(app)
            await ask(app, thread, FIRST).wait()
            response = await ask(app, thread, "테스트 검증 목표", before_send=revoke_on_terminal).wait()
            assert response.events[-1].type == "run.completed"
            assert not any(message["type"] == "http.response.body" and not message.get("more_body")
                           for message in response.messages)
            assert not app.state.conversations.records[thread].decisions

    asyncio.run(scenario())


def test_expired_conversation_requires_a_new_thread():
    async def scenario():
        app = create_app(authenticate=authenticate, retrieval=RetrievalIndex.synthetic())
        async with app.router.lifespan_context(app):
            thread = await new_thread(app)
            store = app.state.conversations
            store.records[thread].touched_at -= store.ttl
            assert (await ask(app, thread, FIRST).wait()).status == 404
            assert thread not in store.records
            new_id = await new_thread(app)
            assert new_id != thread
            assert (await ask(app, new_id, FIRST).wait()).events[-1].payload["outcome"] == "answered"

    asyncio.run(scenario())
