"""정리 gate를 닫아 둔 채 응답 종료와 task 소유권을 독립적으로 확인한다."""
import asyncio
import gc

import pytest

from aims_agent.knowledge import AuthContext, FakeKnowledge, KnowledgeFailure
from aims_agent.models import RunRequest
from aims_agent.provider_tasks import ProviderTasks
from aims_agent.runner import RunBudget, run_agent

QUESTION = "합성 테스트 프로젝트는 무엇을 검증하나요?"


async def collect_events(provider_tasks, provider, *, cancel=None, timeout=1.0):
    request = RunRequest(thread_id="synthetic-thread", question=QUESTION)
    identity = AuthContext("synthetic-user", frozenset({request.thread_id}))
    return [event async for event in run_agent(
        request, identity, provider,
        provider_tasks=provider_tasks,
        cancel=cancel,
        budget=RunBudget(timeout_seconds=timeout),
    )]


class GatedCleanupKnowledge(FakeKnowledge):
    """취소를 받으면 정리에 들어가고, 시험이 gate를 열어야 반환하거나 실패한다."""

    def __init__(self, *, stage="retrieve", late_error=False):
        super().__init__()
        self.stage = stage
        self.late_error = late_error
        self.entered = asyncio.Event()
        self.cleaning = asyncio.Event()
        self.release_cleanup = asyncio.Event()
        self.finished = asyncio.Event()

    async def retrieve(self, *args):
        result = await super().retrieve(*args)
        if self.stage == "retrieve":
            return await self.wait_for_cancellation(result)
        return result

    async def resolve(self, *args):
        result = await super().resolve(*args)
        if self.stage == "resolve":
            return await self.wait_for_cancellation(result)
        return result

    async def wait_for_cancellation(self, result):
        self.entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cleaning.set()
            await self.release_cleanup.wait()
            if self.late_error:
                raise RuntimeError("test-only-do-not-publish") from None
            return result
        finally:
            self.finished.set()


@pytest.mark.parametrize("stage", ["retrieve", "resolve"])
@pytest.mark.parametrize("trigger", ["timeout", "cancel", "consumer_cancel"])
@pytest.mark.parametrize("late_error", [False, True])
def test_run_stops_before_cleanup_finishes_and_discards_late_completion(stage, trigger, late_error):
    async def scenario():
        provider = GatedCleanupKnowledge(stage=stage, late_error=late_error)
        provider_tasks = ProviderTasks(cleanup_grace_seconds=0.01)
        cancel = asyncio.Event()
        loop = asyncio.get_running_loop()
        unhandled_errors = []
        previous_handler = loop.get_exception_handler()
        loop.set_exception_handler(lambda loop, context: unhandled_errors.append(context))
        timeout = 0.02 if trigger == "timeout" else 1.0
        consumer_task = asyncio.create_task(collect_events(provider_tasks, provider, cancel=cancel, timeout=timeout))
        events = []
        try:
            await asyncio.wait_for(provider.entered.wait(), timeout=1)
            if trigger == "cancel":
                cancel.set()
            elif trigger == "consumer_cancel":
                consumer_task.cancel()

            await asyncio.wait_for(provider.cleaning.wait(), timeout=1)
            # gate가 닫혀 있어도 run은 끝나야 한다. wait는 실패 시 task를 취소하지 않는다.
            done, _ = await asyncio.wait([consumer_task], timeout=0.5)
            assert consumer_task in done
            assert not provider.finished.is_set()
            assert provider_tasks.pending_count == 1

            if trigger == "consumer_cancel":
                with pytest.raises(asyncio.CancelledError):
                    consumer_task.result()
            else:
                events = consumer_task.result()
                expected_terminal = "run.error" if trigger == "timeout" else "run.cancelled"
                assert [event.type for event in events] == ["run.started", expected_terminal]
                assert [event.seq for event in events] == [1, 2]
                if trigger == "timeout":
                    assert events[-1].payload["code"] == "timeout"
            wire_before_cleanup = "".join(event.to_sse() for event in events)
        finally:
            # assertion이 실패하더라도 재현용 공급자를 남기지 않는다.
            provider.release_cleanup.set()
            await asyncio.gather(consumer_task, return_exceptions=True)
            await provider_tasks.aclose()
            await asyncio.sleep(0)
            gc.collect()
            loop.set_exception_handler(previous_handler)

        assert provider.finished.is_set()
        assert provider_tasks.pending_count == 0
        assert len(asyncio.all_tasks()) == 1
        assert unhandled_errors == []
        assert "".join(event.to_sse() for event in events) == wire_before_cleanup
        assert "test-only-do-not-publish" not in wire_before_cleanup

    asyncio.run(scenario())


def test_unfinished_cleanup_blocks_new_calls_until_capacity_is_released():
    async def scenario():
        provider = GatedCleanupKnowledge()
        async with ProviderTasks(cleanup_grace_seconds=0.01, max_tasks=1) as provider_tasks:
            try:
                first = await collect_events(provider_tasks, provider, timeout=0.02)
                assert first[-1].payload["code"] == "timeout"
                assert provider_tasks.pending_count == 1

                # 다른 run도 같은 소유자의 상한을 공유한다. 거절 시 공급자 호출은 0회다.
                next_provider = FakeKnowledge()
                rejected = await collect_events(provider_tasks, next_provider)
                assert [event.type for event in rejected] == ["run.started", "run.error"]
                assert rejected[-1].payload["code"] == "dependency_unavailable"
                assert next_provider.calls == 0
            finally:
                provider.release_cleanup.set()
                await asyncio.wait_for(provider.finished.wait(), timeout=1)
                await asyncio.sleep(0)

            assert provider_tasks.pending_count == 0
            recovered = await collect_events(provider_tasks, next_provider)
            assert recovered[-1].payload["outcome"] == "answered"
            assert next_provider.calls == 2

    asyncio.run(scenario())


def test_repeated_consumer_cancellation_keeps_provider_owned_without_recancelling_cleanup():
    async def scenario():
        provider = GatedCleanupKnowledge(late_error=True)
        async with ProviderTasks(cleanup_grace_seconds=0.2) as provider_tasks:
            consumer_task = asyncio.create_task(collect_events(provider_tasks, provider))
            try:
                await asyncio.wait_for(provider.entered.wait(), timeout=1)
                consumer_task.cancel()
                await asyncio.wait_for(provider.cleaning.wait(), timeout=1)
                consumer_task.cancel()

                done, _ = await asyncio.wait([consumer_task], timeout=0.5)
                assert consumer_task in done
                with pytest.raises(asyncio.CancelledError):
                    consumer_task.result()
                assert provider_tasks.pending_count == 1
                assert not provider.finished.is_set()
            finally:
                provider.release_cleanup.set()
                await asyncio.gather(consumer_task, return_exceptions=True)
                await asyncio.wait_for(provider.finished.wait(), timeout=1)

        assert provider_tasks.pending_count == 0
        assert len(asyncio.all_tasks()) == 1

    asyncio.run(scenario())


def test_shutdown_is_bounded_stops_admission_and_retains_unfinished_tasks():
    async def scenario():
        provider_tasks = ProviderTasks(cleanup_grace_seconds=0.01, max_tasks=2)
        providers = [GatedCleanupKnowledge(), GatedCleanupKnowledge(late_error=True)]
        identity = AuthContext("synthetic-user", frozenset({"synthetic-thread"}))
        for provider in providers:
            provider_tasks.start(provider.retrieve, QUESTION, identity)
        shutdown_task = None
        try:
            for provider in providers:
                await asyncio.wait_for(provider.entered.wait(), timeout=1)
            assert provider_tasks.pending_count == 2
            with pytest.raises(KnowledgeFailure):
                provider_tasks.start(FakeKnowledge().retrieve, QUESTION, identity)

            shutdown_task = asyncio.create_task(provider_tasks.aclose())
            done, _ = await asyncio.wait([shutdown_task], timeout=0.5)
            assert shutdown_task in done
            shutdown_task.result()
            assert provider_tasks.pending_count == 2
            with pytest.raises(KnowledgeFailure):
                provider_tasks.start(FakeKnowledge().retrieve, QUESTION, identity)
            assert all(provider.cleaning.is_set() for provider in providers)
            assert all(not provider.finished.is_set() for provider in providers)
        finally:
            for provider in providers:
                provider.release_cleanup.set()
            if shutdown_task is not None:
                await shutdown_task
            await provider_tasks.aclose()

        assert provider_tasks.pending_count == 0
        assert len(asyncio.all_tasks()) == 1
        with pytest.raises(KnowledgeFailure):
            provider_tasks.start(FakeKnowledge().retrieve, QUESTION, identity)

    asyncio.run(scenario())


@pytest.mark.parametrize("kwargs", [
    {"cleanup_grace_seconds": 0},
    {"cleanup_grace_seconds": float("nan")},
    {"cleanup_grace_seconds": 6},
    {"max_tasks": 0},
    {"max_tasks": 1.5},
])
def test_invalid_cleanup_limits_are_rejected(kwargs):
    async def scenario():
        with pytest.raises(ValueError):
            ProviderTasks(**kwargs)

    asyncio.run(scenario())
