"""기존 SSE bytes를 전송하며 disconnect·write timeout과 실행 정리를 맡는다."""
import asyncio
from collections.abc import AsyncIterator

from anyio import CancelScope
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from .conversations import Turn
from .models import Event
from .run_registry import ActiveRun, RunRegistry

_TERMINAL = frozenset({"run.completed", "run.error", "run.cancelled"})


class RunStreamResponse(StreamingResponse):
    def __init__(
        self, events: AsyncIterator[Event], record: ActiveRun, registry: RunRegistry,
        *, send_timeout: float, turn: Turn | None = None,
    ):
        self._events = events
        self._record = record
        self._registry = registry
        self._send_timeout = send_timeout
        self._turn = turn
        self._pending_terminal: str | None = None
        super().__init__(self._frames(), media_type="text/event-stream", headers={
            "Cache-Control": "no-store, no-transform",
            "X-Accel-Buffering": "no",
            "X-AIMS-Run-ID": record.run_id,
        })

    async def _frames(self) -> AsyncIterator[bytes]:
        async for event in self._events:
            if event.type in _TERMINAL:
                # A terminal frame cannot be replaced by a later cancellation.
                self._record.terminal = True
                if self._turn is not None:
                    self._pending_terminal = event.type
            yield event.to_sse().encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self._record.task = asyncio.current_task()

        async def bounded_send(message):
            async with asyncio.timeout(self._send_timeout):
                if (self._turn is not None and self._pending_terminal
                        and message["type"] == "http.response.body" and not message.get("more_body")):
                    completed = self._pending_terminal == "run.completed"
                    # Without a clean EOF the reader discards the completed frame.
                    if completed and (not self._turn.authorized() or self._record.cancel.is_set()):
                        raise OSError("The completed turn was invalidated before the closing write")
                    await send(message)
                    self._turn.close(completed=completed)
                    self._pending_terminal = None
                else:
                    await send(message)

        # 기본 StreamingResponse의 encoding·headers를 재사용한다. ASGI 2.4에서도
        # 다음 write를 기다리지 않고 모델/조회 대기 중 disconnect를 감지한다.
        sender = asyncio.create_task(self.stream_response(bounded_send))
        disconnect = asyncio.create_task(self.listen_for_disconnect(receive))
        try:
            done, _ = await asyncio.wait({sender, disconnect}, return_when=asyncio.FIRST_COMPLETED)
            if sender in done:
                sender.result()
            else:
                disconnect.result()
        except (OSError, TimeoutError):
            # 이미 시작된 응답의 전송 결과가 불명확하다. 추가 terminal을 보내지 않는다.
            pass
        finally:
            self._record.cancel.set()
            for task in (sender, disconnect):
                if not task.done() and task.cancelling() == 0:
                    task.cancel()
            # Starlette/AnyIO의 반복 취소가 core의 제한된 공급자 정리를 끊지 않게 한다.
            with CancelScope(shield=True):
                try:
                    await asyncio.gather(sender, disconnect, return_exceptions=True)
                    await self.body_iterator.aclose()
                    await self._events.aclose()
                finally:
                    if self._turn is not None:
                        self._turn.close()
                    self._registry.finish(self._record)
