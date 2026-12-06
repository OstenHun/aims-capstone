"""단일 이벤트 루프에서 실행 소유자·취소 신호·짧은 종료 기록을 관리한다."""
import asyncio
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from time import monotonic
from uuid import uuid4

from .knowledge import AuthContext


class RegistryFailure(Exception):
    def __init__(self, code: str):
        self.code = code


@dataclass
class ActiveRun:
    run_id: str
    principal: str
    thread_id: str
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    terminal: bool = False
    task: asyncio.Task | None = None


@dataclass(frozen=True)
class FinishedRun:
    principal: str
    thread_id: str
    finished_at: float


class RunRegistry:
    def __init__(self, *, max_active: int = 16, max_finished: int = 128, ttl_seconds: float = 60):
        if type(max_active) is not int or not 1 <= max_active <= 128:
            raise ValueError("max_active must be between 1 and 128")
        if type(max_finished) is not int or not 1 <= max_finished <= 1024:
            raise ValueError("max_finished must be between 1 and 1024")
        if not 0 < ttl_seconds <= 3600:
            raise ValueError("ttl_seconds must be greater than 0 and at most 3600")
        self.max_active = max_active
        self.max_finished = max_finished
        self.ttl_seconds = ttl_seconds
        self._active: dict[str, ActiveRun] = {}
        self._finished: OrderedDict[str, FinishedRun] = OrderedDict()
        self._closed = False
        self._loop = asyncio.get_running_loop()

    @property
    def active_count(self) -> int:
        return len(self._active)

    @property
    def finished_count(self) -> int:
        self._prune()
        return len(self._finished)

    @property
    def closed(self) -> bool:
        return self._closed

    def register(
        self, identity: AuthContext, thread_id: str, *, authorize: Callable[[str], bool] | None = None,
    ) -> ActiveRun:
        self._check_loop()
        self._prune()
        if self._closed:
            raise RegistryFailure("server_stopping")
        if not (authorize or identity.allows)(thread_id):
            raise RegistryFailure("run_unavailable")
        if self.active_count >= self.max_active:
            raise RegistryFailure("run_limit")
        run_id = f"run-{uuid4().hex}"
        if run_id in self._active or run_id in self._finished:
            raise RegistryFailure("run_id_collision")
        record = ActiveRun(run_id, identity.principal, thread_id)
        self._active[run_id] = record
        return record

    def request_cancel(
        self, run_id: str, identity: AuthContext, *, authorize: Callable[[str], bool] | None = None,
    ) -> str:
        self._check_loop()
        self._prune()
        record = self._active.get(run_id) or self._finished.get(run_id)
        if (record is None or record.principal != identity.principal
                or not (authorize or identity.allows)(record.thread_id)):
            raise RegistryFailure("run_unavailable")
        if isinstance(record, FinishedRun) or record.terminal:
            return "already_terminal"
        record.cancel.set()
        return "cancel_requested"

    def finish(self, record: ActiveRun) -> None:
        self._check_loop()
        if self._active.get(record.run_id) is not record:
            return
        del self._active[record.run_id]
        self._prune()
        self._finished[record.run_id] = FinishedRun(record.principal, record.thread_id, monotonic())
        while len(self._finished) > self.max_finished:
            self._finished.popitem(last=False)

    async def aclose(self, grace_seconds: float = 1) -> None:
        """신규 접수를 막고 실행 취소 → 대기 → 전송 task 취소 순서로 종료한다."""
        self._check_loop()
        self._closed = True
        for record in tuple(self._active.values()):
            record.cancel.set()
            if record.task is None:
                self.finish(record)
        tasks = {r.task for r in self._active.values() if r.task is not None and not r.task.done()}
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=grace_seconds)
            for task in pending:
                if task.cancelling() == 0:
                    task.cancel()
            if pending:
                # 기다림을 무제한 연장하지 않는다. 남은 실행은 _active가 계속 소유한다.
                await asyncio.wait(pending, timeout=grace_seconds)

    def _prune(self) -> None:
        while self._finished:
            first = next(iter(self._finished.values()))
            if monotonic() - first.finished_at < self.ttl_seconds:
                break
            self._finished.popitem(last=False)

    def _check_loop(self) -> None:
        if asyncio.get_running_loop() is not self._loop:
            raise RuntimeError("RunRegistry must stay on its original event loop")
