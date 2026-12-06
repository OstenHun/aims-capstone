"""Public request, response, and streaming-event contracts.

Every object crossing the HTTP boundary is defined here.  Stream events form a
Pydantic discriminated union so the same contract can generate JSON Schema and
client-side types/validators.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Union
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    field_validator,
)


PROTOCOL_VERSION = "aims.agent.v1"

Identifier = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$",
    ),
]


class StrictModel(BaseModel):
    """Base model that rejects accidental or model-invented fields."""

    model_config = ConfigDict(extra="forbid")


def _require_unique(values: list[str]) -> list[str]:
    if len(values) != len(set(values)):
        raise ValueError("identifiers must be unique")
    return values


class VisibleGraph(StrictModel):
    """Optional client view context, always scoped to ``graph_generation``."""

    node_ids: list[Identifier] = Field(default_factory=list, max_length=200)
    edge_ids: list[Identifier] = Field(default_factory=list, max_length=400)
    relation_types: list[Identifier] = Field(default_factory=list, max_length=50)

    _unique_nodes = field_validator("node_ids")(_require_unique)
    _unique_edges = field_validator("edge_ids")(_require_unique)
    _unique_relations = field_validator("relation_types")(_require_unique)


class RunRequest(StrictModel):
    protocol_version: Literal[PROTOCOL_VERSION] = PROTOCOL_VERSION
    thread_id: Identifier
    question: str = Field(min_length=1, max_length=4_000)
    graph_generation: Identifier
    visible_graph: VisibleGraph | None = None

    @field_validator("question")
    @classmethod
    def question_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question must not be blank")
        return value


class GraphTargets(StrictModel):
    # ``focus_subgraph`` always needs at least one node anchor. Edge-only
    # commands are deliberately outside the v1 contract because both renderer
    # adapters focus their viewport from node bounds.
    node_ids: list[Identifier] = Field(min_length=1, max_length=50)
    edge_ids: list[Identifier] = Field(default_factory=list, max_length=100)

    _unique_nodes = field_validator("node_ids")(_require_unique)
    _unique_edges = field_validator("edge_ids")(_require_unique)

class GraphView(StrictModel):
    fit: Literal["targets"] = "targets"
    padding_px: int = Field(default=48, ge=0, le=256)


class GraphEmphasis(StrictModel):
    dim_others: bool = True
    hide_unrelated_edges: bool = True


class GraphTransition(StrictModel):
    duration_ms: int = Field(default=600, ge=0, le=5_000)


class GraphCommandPayload(StrictModel):
    """One atomic, idempotent graph mutation command for protocol v1."""

    command_id: UUID
    op: Literal["focus_subgraph"] = "focus_subgraph"
    targets: GraphTargets
    relation_types: list[Identifier] = Field(default_factory=list, max_length=20)
    view: GraphView = Field(default_factory=GraphView)
    emphasis: GraphEmphasis = Field(default_factory=GraphEmphasis)
    transition: GraphTransition = Field(default_factory=GraphTransition)
    fallback: Literal["show_overview"] = "show_overview"

    _unique_relations = field_validator("relation_types")(_require_unique)


NoopReason = Literal[
    "unsupported_question",
    "invalid_graph_context",
    "invalid_planner_command",
    "cancelled",
]


class GraphNoopPayload(StrictModel):
    reason: NoopReason
    fallback: Literal["show_overview"] = "show_overview"


class Citation(StrictModel):
    source_id: Identifier
    title: str = Field(min_length=1, max_length=200)


class RunStartedPayload(StrictModel):
    thread_id: Identifier


class AnswerStartedPayload(StrictModel):
    message_id: Identifier


class AnswerDeltaPayload(StrictModel):
    message_id: Identifier
    text: str = Field(min_length=1, max_length=1_000)


class AnswerCompletedPayload(StrictModel):
    message_id: Identifier
    citations: list[Citation] = Field(default_factory=list, max_length=20)


class RunCompletedPayload(StrictModel):
    message_id: Identifier


class RunErrorPayload(StrictModel):
    code: Literal["internal_error", "run_cancelled"]
    message: str = Field(min_length=1, max_length=256)
    retryable: bool


class BaseEvent(StrictModel):
    protocol_version: Literal[PROTOCOL_VERSION] = PROTOCOL_VERSION
    run_id: UUID
    seq: int = Field(ge=1)
    graph_generation: Identifier
    timestamp: datetime

    @field_validator("timestamp")
    @classmethod
    def timestamp_must_have_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        return value


class RunStartedEvent(BaseEvent):
    type: Literal["run.started"] = "run.started"
    payload: RunStartedPayload


class GraphCommandEvent(BaseEvent):
    type: Literal["graph.command"] = "graph.command"
    payload: GraphCommandPayload


class GraphNoopEvent(BaseEvent):
    type: Literal["graph.noop"] = "graph.noop"
    payload: GraphNoopPayload


class AnswerStartedEvent(BaseEvent):
    type: Literal["answer.started"] = "answer.started"
    payload: AnswerStartedPayload


class AnswerDeltaEvent(BaseEvent):
    type: Literal["answer.delta"] = "answer.delta"
    payload: AnswerDeltaPayload


class AnswerCompletedEvent(BaseEvent):
    type: Literal["answer.completed"] = "answer.completed"
    payload: AnswerCompletedPayload


class RunCompletedEvent(BaseEvent):
    type: Literal["run.completed"] = "run.completed"
    payload: RunCompletedPayload


class RunErrorEvent(BaseEvent):
    type: Literal["run.error"] = "run.error"
    payload: RunErrorPayload


StreamEvent = Annotated[
    Union[
        RunStartedEvent,
        GraphCommandEvent,
        GraphNoopEvent,
        AnswerStartedEvent,
        AnswerDeltaEvent,
        AnswerCompletedEvent,
        RunCompletedEvent,
        RunErrorEvent,
    ],
    Field(discriminator="type"),
]

STREAM_EVENT_ADAPTER: TypeAdapter[StreamEvent] = TypeAdapter(StreamEvent)


class CancelResponse(StrictModel):
    run_id: UUID
    status: Literal["cancellation_requested"] = "cancellation_requested"


class HealthResponse(StrictModel):
    status: Literal["ok"] = "ok"
    protocol_version: Literal[PROTOCOL_VERSION] = PROTOCOL_VERSION
