"""조회·모델 task의 생성, 제한된 정리 대기, 늦은 완료 회수를 소유한다."""
import asyncio
from collections.abc import Callable, Collection, Coroutine
from typing import Any, TypeVar

from .knowledge import KnowledgeFailure

Result = TypeVar("Result")


class ProviderTasks:
    """같은 이벤트 루프의 여러 run이 공유하는 공급자 task 소유자.

    애플리케이션 수명 동안 유지하고 종료 시 aclose()를 호출한다.
    정리 유예가 지나도 task 참조를 보유한다. 강제 종료를 보장하지는 않는다.
    """

    def __init__(self, *, cleanup_grace_seconds: float = 0.1, max_tasks: int = 16):
        if not 0 < cleanup_grace_seconds <= 5:
            raise ValueError("cleanup_grace_seconds must be greater than 0 and at most 5")
        if type(max_tasks) is not int or max_tasks < 1:
            raise ValueError("max_tasks must be a positive integer")
        self.cleanup_grace_seconds = cleanup_grace_seconds
        self.max_tasks = max_tasks
        self._loop = asyncio.get_running_loop()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._closed = False

    @property
    def pending_count(self) -> int:
        """현재 실행 중이거나 취소 후 아직 정리 중인 task 수."""
        return sum(not task.done() for task in self._tasks)

    def start(self, operation: Callable[..., Coroutine[Any, Any, Result]], *args: Any) -> asyncio.Task[Result]:
        self._check_loop()
        if self._closed or self.pending_count >= self.max_tasks:
            # 수용 여부를 먼저 검사해 거절된 coroutine을 만들거나 실행하지 않는다.
            raise KnowledgeFailure()
        task = asyncio.create_task(operation(*args))
        self._tasks.add(task)
        task.add_done_callback(self._on_done)
        return task

    async def cancel_and_wait(self, tasks: Collection[asyncio.Task]) -> None:
        """취소를 요청하고 유예 시간까지만 기다린다. 미완료 task는 계속 추적한다."""
        self._check_loop()
        pending = {task for task in tasks if not task.done()}
        for task in pending:
            # 진행 중인 finally 정리를 반복 취소로 끊지 않는다.
            if task.cancelling() == 0:
                task.cancel()
        if pending:
            # wait_for는 취소 완료를 다시 기다릴 수 있으므로 여기서는 wait를 쓴다.
            # 호출자가 재차 취소되어도 _tasks가 공급자 task의 소유권을 유지한다.
            await asyncio.wait(pending, timeout=self.cleanup_grace_seconds)

    async def aclose(self) -> None:
        """새 작업을 막고 남은 작업에 한 번의 정리 유예를 준다."""
        self._check_loop()
        self._closed = True
        await self.cancel_and_wait(tuple(self._tasks))

    async def __aenter__(self):
        self._check_loop()
        if self._closed:
            raise RuntimeError("ProviderTasks is already closed")
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        await self.aclose()

    def _on_done(self, task: asyncio.Task) -> None:
        if not task.cancelled():
            # 결과를 게시하지 않는다. 예외도 회수만 하고 원문이나 비밀값은 기록하지 않는다.
            task.exception()
        self._tasks.discard(task)

    def _check_loop(self) -> None:
        if asyncio.get_running_loop() is not self._loop:
            raise RuntimeError("ProviderTasks must stay on its original event loop")
