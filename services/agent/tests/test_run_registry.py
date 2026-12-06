"""실행 소유권·종료 기록·수용 한도는 공급자 task 한도와 별개다."""
import asyncio
from types import SimpleNamespace

import pytest

from aims_agent import run_registry
from aims_agent.knowledge import AuthContext
from aims_agent.run_registry import RegistryFailure, RunRegistry


def owner(principal="owner", threads=frozenset({"synthetic-thread"})):
    return AuthContext(principal, threads)


def test_cancel_is_idempotent_and_terminal_wins_late_cancellation():
    async def scenario():
        registry = RunRegistry()
        record = registry.register(owner(), "synthetic-thread")
        assert registry.request_cancel(record.run_id, owner()) == "cancel_requested"
        assert registry.request_cancel(record.run_id, owner()) == "cancel_requested"
        assert record.cancel.is_set()
        record.terminal = True
        assert registry.request_cancel(record.run_id, owner()) == "already_terminal"
        registry.finish(record)
        registry.finish(record)
        assert registry.active_count == 0
        assert registry.finished_count == 1
        assert registry.request_cancel(record.run_id, owner()) == "already_terminal"
    asyncio.run(scenario())


@pytest.mark.parametrize("finished", [False, True])
def test_foreign_owner_revoked_access_and_missing_id_are_indistinguishable(finished):
    async def scenario():
        registry = RunRegistry()
        record = registry.register(owner(), "synthetic-thread")
        if finished:
            registry.finish(record)
        for run_id, identity in [
            (record.run_id, owner("intruder")), ("unknown", owner()),
            (record.run_id, owner(threads=frozenset({"other-thread"}))),
        ]:
            with pytest.raises(RegistryFailure) as failure:
                registry.request_cancel(run_id, identity)
            assert failure.value.code == "run_unavailable"
        assert not record.cancel.is_set()
    asyncio.run(scenario())


def test_finished_records_expire_without_keeping_question_or_answer(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(run_registry, "monotonic", lambda: now[0])

    async def scenario():
        registry = RunRegistry(ttl_seconds=1)
        record = registry.register(owner(), "synthetic-thread")
        registry.finish(record)
        assert set(vars(registry._finished[record.run_id])) == {"principal", "thread_id", "finished_at"}
        now[0] = 11.0
        assert registry.finished_count == 0
        with pytest.raises(RegistryFailure) as failure:
            registry.request_cancel(record.run_id, owner())
        assert failure.value.code == "run_unavailable"
    asyncio.run(scenario())


def test_finished_record_cap_evicts_oldest_and_does_not_evict_active_run():
    async def scenario():
        registry = RunRegistry(max_finished=2)
        active = registry.register(owner(), "synthetic-thread")
        records = [registry.register(owner(), "synthetic-thread") for _ in range(3)]
        for record in records:
            registry.finish(record)
        assert registry.finished_count == 2
        with pytest.raises(RegistryFailure) as failure:
            registry.request_cancel(records[0].run_id, owner())
        assert failure.value.code == "run_unavailable"
        for record in records[1:]:
            assert registry.request_cancel(record.run_id, owner()) == "already_terminal"
        assert registry.active_count == 1
        assert registry.request_cancel(active.run_id, owner()) == "cancel_requested"
    asyncio.run(scenario())


def test_capacity_returns_only_when_run_is_finished():
    async def scenario():
        registry = RunRegistry(max_active=1)
        record = registry.register(owner(), "synthetic-thread")
        registry.request_cancel(record.run_id, owner())
        with pytest.raises(RegistryFailure) as failure:
            registry.register(owner(), "synthetic-thread")
        assert failure.value.code == "run_limit"
        registry.finish(record)
        assert registry.register(owner(), "synthetic-thread").run_id != record.run_id
    asyncio.run(scenario())


def test_id_collision_never_overwrites_owner_or_finished_record(monkeypatch):
    monkeypatch.setattr(run_registry, "uuid4", lambda: SimpleNamespace(hex="a" * 32))

    async def scenario():
        registry = RunRegistry()
        record = registry.register(owner(), "synthetic-thread")
        for finished in (False, True):
            if finished:
                registry.finish(record)
            with pytest.raises(RegistryFailure) as failure:
                registry.register(owner("intruder"), "synthetic-thread")
            assert failure.value.code == "run_id_collision"
            assert registry.request_cancel(record.run_id, owner()) == ("already_terminal" if finished else "cancel_requested")
    asyncio.run(scenario())


def test_shutdown_cancels_unstarted_runs_and_blocks_registration():
    async def scenario():
        registry = RunRegistry()
        record = registry.register(owner(), "synthetic-thread")
        await registry.aclose(0.02)
        assert record.cancel.is_set()
        assert registry.active_count == 0
        with pytest.raises(RegistryFailure) as failure:
            registry.register(owner(), "synthetic-thread")
        assert failure.value.code == "server_stopping"
    asyncio.run(scenario())


@pytest.mark.parametrize("settings", [
    {"max_active": 0}, {"max_active": True}, {"max_active": 129},
    {"max_finished": 0}, {"max_finished": 1025}, {"ttl_seconds": 0}, {"ttl_seconds": float("nan")},
])
def test_registry_limits_are_validated(settings):
    async def scenario():
        with pytest.raises(ValueError):
            RunRegistry(**settings)
    asyncio.run(scenario())
