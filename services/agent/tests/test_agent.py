import asyncio
import json
import re

import pytest
from pydantic import ValidationError

from aims_agent.knowledge import AuthContext, FakeKnowledge
from aims_agent.models import Event, RunRequest
from aims_agent.provider_tasks import ProviderTasks
from aims_agent.runner import RunBudget, run_agent

QUESTION = "합성 테스트 프로젝트는 무엇을 검증하나요?"


def request(question=QUESTION):
    return RunRequest(thread_id="synthetic-thread", question=question)


def identity():
    return AuthContext("synthetic-user", frozenset({"synthetic-thread"}))


async def collect(provider=None, auth=None, *, provider_tasks=None, **kwargs):
    owns_tasks = provider_tasks is None
    if owns_tasks:
        provider_tasks = ProviderTasks()
    try:
        return [event async for event in run_agent(
            request(), auth or identity(), provider or FakeKnowledge(),
            provider_tasks=provider_tasks, **kwargs,
        )]
    finally:
        if owns_tasks:
            await provider_tasks.aclose()


def assert_sequence(events):
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert len({e.run_id for e in events}) == 1
    terminal = [e for e in events if e.type in {"run.completed", "run.error", "run.cancelled"}]
    assert terminal == [events[-1]]
    for event in events:
        # Wire round-trip, not just model construction.
        frame = event.to_sse()
        assert frame.startswith(f"id: {event.seq}\nevent: {event.type}\ndata: ")
        assert frame.endswith("\n\n")
        assert Event.model_validate_json(frame.split("data: ", 1)[1].strip()) == event
        assert "test-only-do-not-publish" not in frame


def test_answer_is_resolved_quote_with_matching_claim_and_citation():
    provider = FakeKnowledge()
    events = asyncio.run(collect(provider))
    assert_sequence(events)
    assert [e.type for e in events] == [
        "run.started", "graph.noop", "answer.started", "answer.delta",
        "answer.completed", "run.completed",
    ]
    assert provider.calls == 2
    graph, started, delta, completed = [e.payload for e in events[1:5]]
    citation = started["citations"][0]
    assert started["claims"] == [{"part_index": 0, "evidence_ids": [citation["evidence_id"]]}]
    raw_source = provider._pack["sources"][0]
    locator = citation["locator"]
    expected_quote = raw_source["text"][locator["start"]:locator["end"]]
    assert delta["text"] == "합성 문서의 발췌: " + expected_quote
    assert all(p["bundle_id"] == graph["bundle_id"] and p["generation"] == graph["generation"]
               for p in (started, delta, completed))
    assert citation["source_version"] == raw_source["source_version"]
    assert graph["fallback"] == "preserve_view"
    assert completed["part_count"] == 1
    assert events[-1].payload["outcome"] == "answered"


@pytest.mark.parametrize("run_id", ["server-run:42.v1_test", "x", "x" * 100])
def test_server_run_id_is_preserved_in_every_event(run_id):
    events = asyncio.run(collect(run_id=run_id))

    assert_sequence(events)
    assert {event.run_id for event in events} == {run_id}
    assert events[-1].payload["outcome"] == "answered"


def test_omitted_or_none_run_id_generates_a_fresh_id():
    async def scenario():
        async with ProviderTasks() as provider_tasks:
            first = await collect(provider_tasks=provider_tasks)
            second = await collect(provider_tasks=provider_tasks, run_id=None)
        return first, second

    first, second = asyncio.run(scenario())
    for events in (first, second):
        assert_sequence(events)
        assert re.fullmatch(r"run-[0-9a-f]{32}", events[0].run_id)
    assert first[0].run_id != second[0].run_id


@pytest.mark.parametrize("run_id", ["", "has space", "line\r\nbreak", "x" * 101, 7, b"server-run", True])
def test_invalid_server_run_id_is_rejected_before_events_or_knowledge_calls(run_id):
    async def scenario():
        provider = FakeKnowledge()
        events = []
        async with ProviderTasks() as provider_tasks:
            with pytest.raises(ValidationError):
                async for event in run_agent(
                    request(), identity(), provider, provider_tasks=provider_tasks, run_id=run_id,
                ):
                    events.append(event)
            assert events == []
            assert provider.calls == 0
            assert provider_tasks.pending_count == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("run_options", [{}, {"run_id": "server-run-cancelled"}], ids=["omitted-id", "server-id"])
def test_precancelled_run_makes_no_calls_and_preserves_server_id(run_options):
    async def scenario():
        cancel = asyncio.Event()
        cancel.set()
        provider = FakeKnowledge()
        events = await collect(provider, cancel=cancel, **run_options)
        assert provider.calls == 0
        return events

    events = asyncio.run(scenario())
    assert_sequence(events)
    assert [event.type for event in events] == ["run.cancelled"]
    if "run_id" in run_options:
        assert events[0].run_id == run_options["run_id"]


def test_unknown_question_abstains_without_fake_success_or_source_leak():
    async def scenario():
        provider = FakeKnowledge()
        async with ProviderTasks() as provider_tasks:
            events = [e async for e in run_agent(
                request("없는 프로젝트에 대해 알려줘"), identity(), provider, provider_tasks=provider_tasks,
            )]
        assert provider.calls == 1
        return events

    events = asyncio.run(scenario())
    assert_sequence(events)
    assert [e.type for e in events] == ["run.started", "graph.noop", "run.completed"]
    assert events[-1].payload == {"outcome": "abstained", "reason_code": "no_evidence"}
    assert "synthetic-source-test" not in "".join(e.to_sse() for e in events)


def test_fake_lookup_results_cannot_mutate_the_pack_or_reuse_bundle_id_for_empty_results():
    async def scenario():
        provider = FakeKnowledge()
        first = await provider.retrieve(QUESTION, identity())
        original_locator = first["evidence"][0]["locator"].copy()
        first["evidence"][0]["locator"]["end"] = original_locator["end"] + 1
        again = await provider.retrieve(QUESTION, identity())
        assert again["evidence"][0]["locator"] == original_locator
        empty = await provider.retrieve("unknown", identity())
        assert empty["evidence"] == []
        assert empty["bundle_id"] != again["bundle_id"]

    asyncio.run(scenario())


@pytest.mark.parametrize("auth", [
    AuthContext("", frozenset({"synthetic-thread"})),
    AuthContext("synthetic-user", frozenset({"other-thread"})),
    AuthContext("synthetic-user", frozenset({"synthetic-thread"}), active=False),
])
def test_denied_identity_never_calls_knowledge(auth):
    provider = FakeKnowledge()
    events = asyncio.run(collect(provider, auth))
    assert_sequence(events)
    assert provider.calls == 0
    assert events[-1].payload["code"] == "denied_or_unavailable"


@pytest.mark.parametrize("extra", [
    {"role": "admin"}, {"source_text": "injected"}, {"model": "external"},
    {"run_id": "client-supplied-run"},
    {"protocol_version": "aims.agent.v1"}, {"question": " "}, {"question": "x" * 1001},
])
def test_untrusted_request_fields_are_rejected(extra):
    with pytest.raises(ValidationError):
        RunRequest.model_validate({"thread_id": "synthetic-thread", "question": QUESTION, **extra})


class AlteredKnowledge(FakeKnowledge):
    def __init__(self, alter):
        super().__init__()
        self.alter = alter

    async def retrieve(self, *args):
        result = await super().retrieve(*args)
        self.alter(result)
        return result


@pytest.mark.parametrize("alter,code", [
    (lambda b: b["evidence"][0].update(generation="other-generation"), "invalid_generation"),
    (lambda b: b.update(generation="other-generation"), "invalid_generation"),
    (lambda b: b["evidence"][0].update(excerpt="fabricated claim"), "invalid_provenance"),
    (lambda b: b["evidence"][0]["locator"].update(end=999), "invalid_provenance"),
    (lambda b: b["evidence"][0]["locator"].update(start=3, end=2), "invalid_provenance"),
    (lambda b: b["evidence"][0].pop("source_version"), "invalid_provenance"),
    (lambda b: b["evidence"][0].update(source_version="missing-revision"), "invalid_provenance"),
    (lambda b: b["evidence"][0]["locator"].update(block_id="synthetic-source-test"), "invalid_provenance"),
    (lambda b: b["evidence"].append(b["evidence"][0]), "invalid_provenance"),
    (lambda b: b["evidence"][0].update(sensitivity="internal"), "invalid_provenance"),
    (lambda b: b.update(policy_revision="different-policy"), "denied_or_unavailable"),
    (lambda b: b.update(unexpected="private-marker"), "invalid_provenance"),
])
def test_invalid_bundle_never_publishes_graph_or_answer(alter, code):
    events = asyncio.run(collect(AlteredKnowledge(alter)))
    assert_sequence(events)
    assert [e.type for e in events] == ["run.started", "run.error"]
    assert events[-1].payload["code"] == code
    assert "private-marker" not in "".join(e.to_sse() for e in events)


@pytest.mark.parametrize("changes,reason", [
    ({"completeness": "partial"}, "partial_result_not_approved"),
    ({"conflicts": ["synthetic-conflict"]}, "conflicting_evidence"),
])
def test_partial_or_conflicting_knowledge_abstains(changes, reason):
    events = asyncio.run(collect(AlteredKnowledge(lambda b: b.update(changes))))
    assert_sequence(events)
    assert events[-1].payload == {"outcome": "abstained", "reason_code": reason}
    assert all(not e.type.startswith("answer.") for e in events)


@pytest.mark.parametrize("budget", [RunBudget(max_calls=1), RunBudget(max_excerpt_chars=1)])
def test_budget_exhaustion_has_no_partial_answer(budget):
    provider = FakeKnowledge()
    events = asyncio.run(collect(provider, budget=budget))
    assert_sequence(events)
    assert provider.calls == 1
    assert events[-1].payload["code"] == "budget_exceeded"


class WaitingKnowledge(FakeKnowledge):
    def __init__(self):
        super().__init__()
        self.entered = asyncio.Event()
        self.cleaned = asyncio.Event()

    async def retrieve(self, *args):
        self.entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.cleaned.set()


def test_timeout_cancels_and_awaits_provider():
    async def scenario():
        provider = WaitingKnowledge()
        events = await collect(provider, budget=RunBudget(timeout_seconds=0.02))
        assert provider.cleaned.is_set()
        assert len(asyncio.all_tasks()) == 1
        return events

    events = asyncio.run(scenario())
    assert_sequence(events)
    assert events[-1].payload["code"] == "timeout"


def test_revocation_before_lookup_returns_blocks_all_publication():
    class RevokingKnowledge(FakeKnowledge):
        async def retrieve(self, question, auth):
            raw = await super().retrieve(question, auth)
            auth.active = False
            return raw

    events = asyncio.run(collect(RevokingKnowledge()))
    assert_sequence(events)
    assert [e.type for e in events] == ["run.started", "run.error"]
    assert events[-1].payload["code"] == "denied_or_unavailable"


@pytest.mark.parametrize("field,value,code", [
    ("source_id", "different-source", "invalid_provenance"),
    ("source_version", "newest-revision", "invalid_provenance"),
    ("generation", "different-generation", "invalid_generation"),
    ("block_id", "different-block", "invalid_provenance"),
])
def test_resolver_cannot_silently_substitute_another_source(field, value, code):
    class SubstitutingKnowledge(FakeKnowledge):
        async def resolve(self, *args):
            source = await super().resolve(*args)
            return source.model_copy(update={field: value})

    events = asyncio.run(collect(SubstitutingKnowledge()))
    assert_sequence(events)
    assert [e.type for e in events] == ["run.started", "run.error"]
    assert events[-1].payload["code"] == code


def test_cancel_during_lookup_and_late_result_are_fenced():
    async def scenario():
        provider = WaitingKnowledge()
        cancel = asyncio.Event()
        task = asyncio.create_task(collect(provider, cancel=cancel))
        await provider.entered.wait()
        cancel.set()
        events = await task
        assert provider.cleaned.is_set()
        assert len(asyncio.all_tasks()) == 1
        return events

    events = asyncio.run(scenario())
    assert_sequence(events)
    assert [e.type for e in events] == ["run.started", "run.cancelled"]


def test_consumer_task_cancellation_propagates_and_cleans_up():
    async def scenario():
        provider = WaitingKnowledge()
        task = asyncio.create_task(collect(provider))
        await provider.entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert provider.cleaned.is_set()
        assert len(asyncio.all_tasks()) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("stage", ["retrieve", "resolve"])
def test_provider_cancellation_is_an_error_without_cancelling_the_consumer(stage):
    async def cancel_this_task():
        asyncio.current_task().cancel()
        await asyncio.sleep(0)

    class SelfCancellingKnowledge(FakeKnowledge):
        async def retrieve(self, *args):
            if stage == "retrieve":
                await cancel_this_task()
            return await super().retrieve(*args)

        async def resolve(self, *args):
            if stage == "resolve":
                await cancel_this_task()
            return await super().resolve(*args)

    async def scenario():
        events = await collect(SelfCancellingKnowledge())
        assert asyncio.current_task().cancelling() == 0
        assert len(asyncio.all_tasks()) == 1
        return events

    events = asyncio.run(scenario())
    assert_sequence(events)
    assert [event.type for event in events] == ["run.started", "run.error"]
    assert events[-1].payload == {"code": "dependency_unavailable", "retryable": False}


@pytest.mark.parametrize("action,terminal", [("revoke", "run.error"), ("cancel", "run.cancelled"), ("policy", "run.error")])
def test_publication_fence_invalidates_already_sent_results(action, terminal):
    async def scenario():
        auth = identity()
        cancel = asyncio.Event()
        async with ProviderTasks() as provider_tasks:
            stream = run_agent(request(), auth, FakeKnowledge(), provider_tasks=provider_tasks, cancel=cancel)
            events = [await anext(stream), await anext(stream), await anext(stream)]
            if action == "revoke":
                auth.active = False
            elif action == "policy":
                auth.policy_revision = "new-policy"
            else:
                cancel.set()
            events.extend([e async for e in stream])
        return events

    events = asyncio.run(scenario())
    assert_sequence(events)
    assert [e.type for e in events[-2:]] == ["result.invalidated", terminal]
    assert not any(e.type == "answer.delta" for e in events)


def test_terminal_is_final_even_if_cancel_arrives_after_completion():
    async def scenario():
        cancel = asyncio.Event()
        events = []
        async with ProviderTasks() as provider_tasks:
            async for event in run_agent(
                request(), identity(), FakeKnowledge(), provider_tasks=provider_tasks, cancel=cancel,
            ):
                events.append(event)
                if event.type == "run.completed":
                    cancel.set()
        return events

    events = asyncio.run(scenario())
    assert_sequence(events)
    assert events[-1].payload["outcome"] == "answered"


def test_private_provider_exception_is_sanitized():
    class BrokenKnowledge(FakeKnowledge):
        async def retrieve(self, *args):
            raise RuntimeError("private-secret-source-name")

    events = asyncio.run(collect(BrokenKnowledge()))
    assert_sequence(events)
    assert events[-1].payload == {"code": "dependency_unavailable", "retryable": False}
    assert "private-secret-source-name" not in "".join(e.to_sse() for e in events)


def test_event_schema_rejects_unknown_type_and_invalid_payload():
    event = asyncio.run(collect())[0].model_dump()
    with pytest.raises(ValidationError):
        Event.model_validate({**event, "type": "tool.execute"})
    with pytest.raises(ValidationError):
        Event.model_validate({**event, "payload": {"secret": "private"}})
    assert json.loads(Event.model_validate(event).model_dump_json())["seq"] == 1
