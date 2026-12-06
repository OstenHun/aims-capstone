from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from aims_graph_agent.schemas import (
    STREAM_EVENT_ADAPTER,
    AnswerStartedEvent,
    AnswerStartedPayload,
    GraphTargets,
    RunStartedEvent,
    RunStartedPayload,
)
from aims_graph_agent.streaming import EventSequenceGuard, InvalidEventSequence


def _base_event_fields() -> dict[str, object]:
    return {
        "run_id": uuid4(),
        "seq": 1,
        "graph_generation": "aims-demo-2026-08-18",
        "timestamp": datetime.now(timezone.utc),
    }


def test_stream_union_generates_type_discriminator_schema() -> None:
    schema = STREAM_EVENT_ADAPTER.json_schema()

    assert schema["discriminator"]["propertyName"] == "type"
    assert "run.started" in schema["discriminator"]["mapping"]
    assert "graph.command" in schema["discriminator"]["mapping"]
    assert "run.error" in schema["discriminator"]["mapping"]


def test_contract_rejects_extra_fields_and_empty_targets() -> None:
    with pytest.raises(ValidationError):
        RunStartedEvent(
            **_base_event_fields(),
            payload=RunStartedPayload(thread_id="thread:test"),
            invented_by_model=True,
        )

    with pytest.raises(ValidationError):
        GraphTargets(node_ids=[], edge_ids=[])

    with pytest.raises(ValidationError):
        GraphTargets(node_ids=[], edge_ids=["edge-only"])


def test_sequence_guard_rejects_answer_before_graph_action() -> None:
    guard = EventSequenceGuard()
    run_id = uuid4()
    started = RunStartedEvent(
        run_id=run_id,
        seq=1,
        graph_generation="aims-demo-2026-08-18",
        timestamp=datetime.now(timezone.utc),
        payload=RunStartedPayload(thread_id="thread:test"),
    )
    guard.observe(started)

    answer_started = AnswerStartedEvent(
        run_id=run_id,
        seq=2,
        graph_generation="aims-demo-2026-08-18",
        timestamp=datetime.now(timezone.utc),
        payload=AnswerStartedPayload(message_id="message:test"),
    )
    with pytest.raises(InvalidEventSequence):
        guard.observe(answer_started)
