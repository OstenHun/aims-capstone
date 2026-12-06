"""Command-first stream orchestration and standards-compliant SSE framing."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any, TypeVar
from uuid import UUID, uuid4

from anyio import CancelScope

from .graph_catalog import GraphCatalog
from .planner import (
    INVALID_COMMAND_ANSWER,
    INVALID_CONTEXT_ANSWER,
    PlannedResponse,
    Planner,
)
from .registry import RunRegistry
from .schemas import (
    STREAM_EVENT_ADAPTER,
    AnswerCompletedEvent,
    AnswerCompletedPayload,
    AnswerDeltaEvent,
    AnswerDeltaPayload,
    AnswerStartedEvent,
    AnswerStartedPayload,
    BaseEvent,
    GraphCommandEvent,
    GraphCommandPayload,
    GraphNoopEvent,
    GraphNoopPayload,
    RunCompletedEvent,
    RunCompletedPayload,
    RunErrorEvent,
    RunErrorPayload,
    RunRequest,
    RunStartedEvent,
    RunStartedPayload,
    StreamEvent,
)


class InvalidEventSequence(RuntimeError):
    """Raised when server code attempts to violate the public stream contract."""


class EventSequenceGuard:
    """Small state machine that enforces graph action before answer streaming."""

    _ALLOWED: dict[str, frozenset[str]] = {
        "new": frozenset({"run.started"}),
        "started": frozenset({"graph.command", "graph.noop", "run.error"}),
        "graph_ready": frozenset({"answer.started", "run.error"}),
        "answer_streaming": frozenset(
            {"answer.delta", "answer.completed", "run.error"}
        ),
        "answer_complete": frozenset({"run.completed", "run.error"}),
        "terminal": frozenset(),
    }

    def __init__(self) -> None:
        self.state = "new"

    def observe(self, event: StreamEvent) -> None:
        event_type = event.type
        if event_type not in self._ALLOWED[self.state]:
            raise InvalidEventSequence(
                f"event {event_type!r} is invalid while stream is {self.state!r}"
            )

        if event_type == "run.started":
            self.state = "started"
        elif event_type in {"graph.command", "graph.noop"}:
            self.state = "graph_ready"
        elif event_type == "answer.started":
            self.state = "answer_streaming"
        elif event_type == "answer.completed":
            self.state = "answer_complete"
        elif event_type in {"run.completed", "run.error"}:
            self.state = "terminal"


EventT = TypeVar("EventT", bound=BaseEvent)


class EventFactory:
    """Assigns envelopes and validates every event before SSE serialization."""

    def __init__(self, run_id: UUID, graph_generation: str) -> None:
        self.run_id = run_id
        self.graph_generation = graph_generation
        self.seq = 0
        self.guard = EventSequenceGuard()

    def make(self, event_class: type[EventT], payload: Any) -> StreamEvent:
        self.seq += 1
        event = event_class(
            run_id=self.run_id,
            seq=self.seq,
            graph_generation=self.graph_generation,
            timestamp=datetime.now(timezone.utc),
            payload=payload,
        )
        validated = STREAM_EVENT_ADAPTER.validate_python(event)
        self.guard.observe(validated)
        return validated


def encode_sse(event: StreamEvent) -> bytes:
    """Encode one validated event using the WHATWG SSE field format."""

    # model_dump_json escapes embedded line breaks, so the data field remains a
    # single SSE line.  A blank line terminates each event.
    data = event.model_dump_json(exclude_none=True)
    return (
        f"id: {event.seq}\n"
        f"event: {event.type}\n"
        f"data: {data}\n\n"
    ).encode("utf-8")


def _answer_chunks(text: str, chunk_size: int = 36) -> list[str]:
    return [text[index : index + chunk_size] for index in range(0, len(text), chunk_size)]


class _RunCancelled(Exception):
    """A registry cancellation, distinct from a disconnected stream task."""


def _check_cancelled(registry: RunRegistry, run_key: str) -> None:
    if registry.is_cancelled(run_key):
        raise _RunCancelled


async def _plan_with_cancellation(
    planner: Planner, request: RunRequest, registry: RunRegistry, run_key: str
) -> PlannedResponse:
    task = asyncio.create_task(planner.plan(request))
    try:
        while not task.done():
            _check_cancelled(registry, run_key)
            # The registry is thread-safe and also used by synchronous callers.
            # Poll it without blocking the event loop or leaking a worker thread.
            await asyncio.wait({task}, timeout=0.05)
        _check_cancelled(registry, run_key)
        return task.result()
    finally:
        if not task.done():
            task.cancel()
        # Starlette disconnects cancel an AnyIO scope repeatedly. Let the
        # upstream task finish asynchronous cleanup after its first cancel.
        with CancelScope(shield=True):
            await asyncio.gather(task, return_exceptions=True)


async def stream_run(
    *,
    request: RunRequest,
    run_id: UUID,
    registry: RunRegistry,
    catalog: GraphCatalog,
    planner: Planner,
) -> AsyncIterator[bytes]:
    """Yield one complete, ordered SSE run and always release registry state."""

    run_key = str(run_id)
    events = EventFactory(run_id=run_id, graph_generation=request.graph_generation)
    message_id = f"message:{uuid4()}"

    try:
        started = events.make(
            RunStartedEvent,
            RunStartedPayload(thread_id=request.thread_id),
        )
        yield encode_sse(started)
        await asyncio.sleep(0)

        _check_cancelled(registry, run_key)

        context_issue = catalog.context_issue(request)
        if context_issue is not None:
            plan = PlannedResponse(
                graph_action=GraphNoopPayload(reason="invalid_graph_context"),
                answer=INVALID_CONTEXT_ANSWER,
            )
        else:
            plan = await _plan_with_cancellation(planner, request, registry, run_key)
            if isinstance(plan.graph_action, GraphCommandPayload):
                command_issue = catalog.command_issue(
                    request.graph_generation,
                    plan.graph_action,
                )
                if command_issue is not None:
                    plan = PlannedResponse(
                        graph_action=GraphNoopPayload(
                            reason="invalid_planner_command"
                        ),
                        answer=INVALID_COMMAND_ANSWER,
                    )

        _check_cancelled(registry, run_key)
        if isinstance(plan.graph_action, GraphCommandPayload):
            graph_event = events.make(GraphCommandEvent, plan.graph_action)
        else:
            graph_event = events.make(GraphNoopEvent, plan.graph_action)
        yield encode_sse(graph_event)
        await asyncio.sleep(0)

        _check_cancelled(registry, run_key)

        answer_started = events.make(
            AnswerStartedEvent,
            AnswerStartedPayload(message_id=message_id),
        )
        yield encode_sse(answer_started)
        await asyncio.sleep(0)

        for chunk in _answer_chunks(plan.answer):
            _check_cancelled(registry, run_key)

            delta = events.make(
                AnswerDeltaEvent,
                AnswerDeltaPayload(message_id=message_id, text=chunk),
            )
            yield encode_sse(delta)
            await asyncio.sleep(0)

        _check_cancelled(registry, run_key)
        answer_completed = events.make(
            AnswerCompletedEvent,
            AnswerCompletedPayload(
                message_id=message_id,
                citations=plan.citations,
            ),
        )
        yield encode_sse(answer_completed)
        await asyncio.sleep(0)

        _check_cancelled(registry, run_key)
        completed = events.make(
            RunCompletedEvent,
            RunCompletedPayload(message_id=message_id),
        )
        yield encode_sse(completed)
    except _RunCancelled:
        if events.guard.state == "started":
            noop = events.make(
                GraphNoopEvent,
                GraphNoopPayload(reason="cancelled"),
            )
            yield encode_sse(noop)
        cancelled = events.make(
            RunErrorEvent,
            RunErrorPayload(
                code="run_cancelled",
                message="The run was cancelled.",
                retryable=False,
            ),
        )
        yield encode_sse(cancelled)
    except asyncio.CancelledError:
        raise
    except Exception:
        # Never serialize exception text: it may contain raw model output,
        # credentials, graph contents, or implementation details.
        if events.guard.state not in {"new", "terminal"}:
            terminal_error = events.make(
                RunErrorEvent,
                RunErrorPayload(
                    code="internal_error",
                    message="The run failed before completion.",
                    retryable=False,
                ),
            )
            yield encode_sse(terminal_error)
    finally:
        registry.finish(run_key)
