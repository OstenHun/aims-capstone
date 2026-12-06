"""조회 결과를 모델에 연결해도 권한·인용·실행 수명이 유지되는지 검사한다."""
import asyncio
from copy import deepcopy

import pytest

from aims_agent.knowledge import AuthContext, FakeKnowledge, KnowledgeFailure
from aims_agent.models import RunRequest
from aims_agent.provider_tasks import ProviderTasks
from aims_agent.runner import RunBudget, run_agent

QUESTION = "합성 테스트 프로젝트는 무엇을 검증하나요?"
EVIDENCE_ID = "synthetic-evidence-goal"


class RecordingGateway:
    def __init__(self, result=None):
        self.result = {"evidence_ids": [EVIDENCE_ID]} if result is None else result
        self.inputs = []

    async def select(self, context):
        self.inputs.append(context)
        return self.result


async def collect(gateway, *, knowledge=None, identity=None, provider_tasks=None, **kwargs):
    async def consume(owner):
        return [event async for event in run_agent(
            RunRequest(thread_id="synthetic-thread", question=QUESTION),
            identity or AuthContext("synthetic-user", frozenset({"synthetic-thread"})),
            knowledge or FakeKnowledge(), provider_tasks=owner, gateway=gateway, **kwargs,
        )]
    if provider_tasks is not None:
        return await consume(provider_tasks)
    async with ProviderTasks() as owner:
        return await consume(owner)


def assert_terminal(events, kind, code=None):
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    assert len({event.run_id for event in events}) == 1
    assert [event for event in events if event.type in {
        "run.error", "run.cancelled", "run.completed",
    }] == [events[-1]]
    assert events[-1].type == kind
    if code:
        assert events[-1].payload["code"] == code
    assert "test-only-do-not-publish" not in "".join(event.to_sse() for event in events)


def test_model_receives_verified_minimal_context_once_and_server_publishes_quote():
    gateway = RecordingGateway()
    knowledge = FakeKnowledge()
    events = asyncio.run(collect(gateway, knowledge=knowledge, run_id="server-model-run"))
    assert_terminal(events, "run.completed")
    assert knowledge.calls == 2
    assert len(gateway.inputs) == 1
    assert gateway.inputs[0].model_dump() == {
        "question": QUESTION,
        "evidence": ({"evidence_id": EVIDENCE_ID, "excerpt": knowledge._pack["sources"][0]["text"]},),
    }
    assert events[3].payload["text"] == "합성 문서의 발췌: " + knowledge._pack["sources"][0]["text"]
    assert events[2].payload["claims"] == [{"part_index": 0, "evidence_ids": [EVIDENCE_ID]}]
    assert all(event.run_id == "server-model-run" for event in events)


def test_selection_changes_only_selected_parts_and_matching_citations():
    knowledge = FakeKnowledge()
    second = deepcopy(knowledge._pack["bundle"]["evidence"][0])
    second.update(evidence_id="synthetic-second", excerpt=second["excerpt"][:10])
    second["locator"]["end"] = 10
    knowledge._pack["bundle"]["evidence"].append(second)
    gateway = RecordingGateway({"evidence_ids": ["synthetic-second"]})
    events = asyncio.run(collect(gateway, knowledge=knowledge))
    assert_terminal(events, "run.completed")
    assert knowledge.calls == 3
    assert events[2].payload["claims"] == [{"part_index": 0, "evidence_ids": ["synthetic-second"]}]
    assert [item["evidence_id"] for item in events[2].payload["citations"]] == ["synthetic-second"]
    assert events[3].payload["text"] == "합성 문서의 발췌: " + second["excerpt"]
    assert events[4].payload["part_count"] == 1


@pytest.mark.parametrize("candidate", [
    {}, {"evidence_ids": []}, {"evidence_ids": ["not-retrieved"]},
    {"evidence_ids": [EVIDENCE_ID, EVIDENCE_ID]}, {"evidence_ids": [1]},
    {"evidence_ids": [EVIDENCE_ID], "answer": "test-only-do-not-publish"},
    {"evidence_ids": [EVIDENCE_ID], "tool": "delete_document"},
    {"evidence_ids": [EVIDENCE_ID] * 5}, "test-only-do-not-publish", [],
])
def test_untrusted_selection_is_rejected_before_graph_or_answer(candidate):
    events = asyncio.run(collect(RecordingGateway(candidate)))
    assert_terminal(events, "run.error", "invalid_model_output")
    assert [event.type for event in events] == ["run.started", "run.error"]


@pytest.mark.parametrize("condition", ["empty", "partial", "conflict", "provenance", "generation", "budget", "denied"])
def test_unsuitable_read_results_never_call_model(condition):
    gateway = RecordingGateway()
    knowledge = FakeKnowledge()
    identity = AuthContext("synthetic-user", frozenset({"synthetic-thread"}))
    bundle = knowledge._pack["bundle"]
    kwargs = {}
    if condition == "empty":
        bundle["evidence"] = []
    elif condition == "partial":
        bundle["completeness"] = "partial"
    elif condition == "conflict":
        bundle["conflicts"] = ["synthetic-conflict"]
    elif condition == "provenance":
        bundle["evidence"][0]["excerpt"] = "test-only-do-not-publish"
    elif condition == "generation":
        bundle["evidence"][0]["generation"] = "other"
    elif condition == "budget":
        kwargs["budget"] = RunBudget(max_calls=1)
    else:
        identity.active = False
    events = asyncio.run(collect(gateway, knowledge=knowledge, identity=identity, **kwargs))
    assert gateway.inputs == []
    assert not any(event.type.startswith("answer.") for event in events)
    if condition == "denied":
        assert knowledge.calls == 0


@pytest.mark.parametrize("stage", ["retrieve", "resolve"])
def test_read_tool_failure_does_not_call_model_or_publish_dependency_details(stage):
    class FailedKnowledge(FakeKnowledge):
        async def retrieve(self, *args):
            if stage == "retrieve":
                raise KnowledgeFailure("dependency_unavailable")
            return await super().retrieve(*args)

        async def resolve(self, *args):
            raise RuntimeError("test-only-do-not-publish")

    gateway = RecordingGateway()
    events = asyncio.run(collect(gateway, knowledge=FailedKnowledge()))
    assert gateway.inputs == []
    assert_terminal(events, "run.error", "dependency_unavailable")
    assert len(events) == 2


@pytest.mark.parametrize("stage", ["retrieve", "resolve"])
def test_cancellation_during_read_tool_stops_before_model(stage):
    async def scenario():
        started, cleaned, cancel = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def wait_for_cancel():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        class WaitingKnowledge(FakeKnowledge):
            async def retrieve(self, *args):
                if stage == "retrieve":
                    await wait_for_cancel()
                return await super().retrieve(*args)

            async def resolve(self, *args):
                await wait_for_cancel()

        gateway = RecordingGateway()
        async with ProviderTasks() as owner:
            consumer = asyncio.create_task(collect(
                gateway, knowledge=WaitingKnowledge(), provider_tasks=owner, cancel=cancel,
            ))
            await asyncio.wait_for(started.wait(), 1)
            cancel.set()
            events = await asyncio.wait_for(consumer, 1)
            assert_terminal(events, "run.cancelled")
            assert gateway.inputs == []
            assert cleaned.is_set()
            assert owner.pending_count == 0
    asyncio.run(scenario())


class WaitingGateway:
    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cleaned = asyncio.Event()

    async def select(self, context):
        self.started.set()
        try:
            await self.release.wait()
            return {"evidence_ids": [EVIDENCE_ID]}
        finally:
            self.cleaned.set()


@pytest.mark.parametrize("stop", ["cancel", "timeout", "consumer_cancel", "revoke", "policy_change"])
def test_model_wait_obeys_cancellation_deadline_and_current_authorization(stop):
    async def scenario():
        gateway = WaitingGateway()
        cancel = asyncio.Event()
        identity = AuthContext("synthetic-user", frozenset({"synthetic-thread"}))
        async with ProviderTasks() as owner:
            consumer = asyncio.create_task(collect(
                gateway, identity=identity, provider_tasks=owner, cancel=cancel,
                budget=RunBudget(timeout_seconds=0.15 if stop == "timeout" else 2),
            ))
            await asyncio.wait_for(gateway.started.wait(), 1)
            if stop == "cancel":
                cancel.set()
            elif stop == "consumer_cancel":
                consumer.cancel()
            elif stop in {"revoke", "policy_change"}:
                if stop == "revoke":
                    identity.active = False
                else:
                    identity.policy_revision = "new-policy"
                gateway.release.set()
            if stop == "consumer_cancel":
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(consumer, 1)
            else:
                events = await asyncio.wait_for(consumer, 1)
                if stop == "cancel":
                    assert_terminal(events, "run.cancelled")
                else:
                    assert_terminal(events, "run.error", "timeout" if stop == "timeout" else "denied_or_unavailable")
                assert len(events) == 2
            assert gateway.cleaned.is_set()
            assert owner.pending_count == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("self_cancel", [False, True])
def test_model_failure_is_sanitized_and_does_not_cancel_consumer(self_cancel):
    class FailedGateway:
        async def select(self, context):
            if self_cancel:
                raise asyncio.CancelledError()
            raise RuntimeError("test-only-do-not-publish")
    events = asyncio.run(collect(FailedGateway()))
    assert_terminal(events, "run.error", "dependency_unavailable")
    assert len(events) == 2


@pytest.mark.parametrize("stage", ["retrieve", "gateway"])
def test_provider_failure_after_revocation_uses_current_access_state(stage):
    identity = AuthContext("synthetic-user", frozenset({"synthetic-thread"}))

    class RevokedKnowledge(FakeKnowledge):
        async def retrieve(self, *args):
            identity.active = False
            raise RuntimeError("test-only-do-not-publish")

    class RevokedGateway:
        async def select(self, context):
            identity.active = False
            raise RuntimeError("test-only-do-not-publish")

    events = asyncio.run(collect(
        RevokedGateway() if stage == "gateway" else RecordingGateway(),
        identity=identity, knowledge=RevokedKnowledge() if stage == "retrieve" else FakeKnowledge(),
    ))
    assert_terminal(events, "run.error", "denied_or_unavailable")
    assert len(events) == 2


def test_late_model_result_stays_owned_and_is_never_published():
    async def scenario():
        gateway = WaitingGateway()

        class LateGateway:
            async def select(self, context):
                gateway.started.set()
                try:
                    await gateway.release.wait()
                except asyncio.CancelledError:
                    await gateway.release.wait()
                finally:
                    gateway.cleaned.set()
                return {"evidence_ids": [EVIDENCE_ID]}

        cancel = asyncio.Event()
        async with ProviderTasks(cleanup_grace_seconds=0.02) as owner:
            consumer = asyncio.create_task(collect(LateGateway(), provider_tasks=owner, cancel=cancel))
            try:
                await asyncio.wait_for(gateway.started.wait(), 1)
                cancel.set()
                events = await asyncio.wait_for(consumer, 1)
                assert_terminal(events, "run.cancelled")
                assert len(events) == 2
                assert owner.pending_count == 1
            finally:
                gateway.release.set()
                await asyncio.wait_for(gateway.cleaned.wait(), 1)
            assert owner.pending_count == 0
    asyncio.run(scenario())
