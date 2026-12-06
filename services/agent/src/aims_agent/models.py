"""Internal experimental models. These are not shared or production contracts."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_serializer, model_validator

PROTOCOL = "aims.agent.synthetic.v0"
RETRIEVAL_PROTOCOL = "aims.agent.retrieval.v1"
ProtocolVersion = Literal["aims.agent.synthetic.v0", "aims.agent.retrieval.v1"]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_.:-]{1,100}$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, revalidate_instances="always")


class GraphTarget(Model):
    kind: Literal["node", "edge"]
    id: Identifier


class GraphContext(GraphTarget):
    dataset_id: Identifier
    generation: Identifier


class RunRequest(Model):
    protocol_version: ProtocolVersion = PROTOCOL
    thread_id: Identifier
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    graph_context: GraphContext | None = None


class Locator(Model):
    block_id: Identifier
    start: int = Field(ge=0)
    end: int = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self):
        if self.end <= self.start:
            raise ValueError("Empty or reversed source range")
        return self


class Evidence(Model):
    evidence_id: Identifier
    source_id: Identifier
    source_version: Identifier
    generation: Identifier
    locator: Locator
    excerpt: str = Field(min_length=1, max_length=2000)
    approval: Literal["approved"]
    sensitivity: Literal["synthetic"]
    retrieval_method: Literal["exact_question"]


class Source(Model):
    source_id: Identifier
    source_version: Identifier
    generation: Identifier
    block_id: Identifier
    text: str = Field(min_length=1, max_length=4000)


class EvidenceBundle(Model):
    bundle_id: Identifier
    generation: Identifier
    policy_revision: Identifier
    validity: Literal["valid"]
    completeness: Literal["complete", "partial"]
    evidence: list[Evidence] = Field(max_length=4)
    conflicts: list[Identifier] = Field(default_factory=list, max_length=4)


class Claim(Model):
    part_index: int = Field(ge=0)
    evidence_ids: list[Identifier] = Field(min_length=1, max_length=4)


class Citation(Model):
    evidence_id: Identifier
    source_id: Identifier
    source_version: Identifier
    locator: Locator


class Started(Model):
    pass


class RelatedDocument(Model):
    source_id: Identifier
    title: str = Field(min_length=1, max_length=100)


class RetrievalNotice(Model):
    status: Literal["needs_clarification", "no_match", "no_results"]
    clarification_question: str | None = Field(default=None, min_length=1, max_length=1000)
    # Documents near a question that found no answer, so a member can look further on the map.
    related: list[RelatedDocument] = Field(default_factory=list, max_length=3)

    @model_serializer(mode="wrap")
    def _omit_empty_related(self, handler):
        # Pages opened before this field existed accept a notice without it.
        data = handler(self)
        if not data.get("related"):
            data.pop("related", None)
        return data

    @model_validator(mode="after")
    def valid_question(self):
        if (self.status == "needs_clarification") != bool(self.clarification_question):
            raise ValueError("Inconsistent clarification question")
        return self


class GraphNoop(Model):
    reason_code: Literal["no_graph_context", "no_evidence", "conflicting_evidence", "partial_result_not_approved"]
    fallback: Literal["preserve_view"] = "preserve_view"
    bundle_id: Identifier | None = None
    generation: Identifier | None = None


class AnswerStarted(Model):
    answer_id: Identifier
    bundle_id: Identifier
    generation: Identifier
    # A list answer gives one line per document, up to eight; a single-fact answer stays at four.
    claims: list[Claim] = Field(min_length=1, max_length=8)
    citations: list[Citation] = Field(min_length=1, max_length=8)


class AnswerDelta(Model):
    answer_id: Identifier
    bundle_id: Identifier
    generation: Identifier
    part_index: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=2100)


class AnswerCompleted(Model):
    answer_id: Identifier
    bundle_id: Identifier
    generation: Identifier
    part_count: int = Field(ge=1, le=8)


class Completed(Model):
    outcome: Literal["answered", "abstained"]
    reason_code: Literal["no_evidence", "conflicting_evidence", "partial_result_not_approved"] | None = None


class Error(Model):
    code: Literal["denied_or_unavailable", "invalid_generation", "invalid_provenance", "timeout", "budget_exceeded", "dependency_unavailable", "invalid_model_output"]
    retryable: bool = False


class Cancelled(Model):
    pass


class Invalidated(Model):
    reason_code: Literal["result_unavailable"] = "result_unavailable"


PAYLOADS = {
    "run.started": Started,
    "retrieval.notice": RetrievalNotice,
    "graph.noop": GraphNoop,
    "answer.started": AnswerStarted,
    "answer.delta": AnswerDelta,
    "answer.completed": AnswerCompleted,
    "run.completed": Completed,
    "run.error": Error,
    "run.cancelled": Cancelled,
    "result.invalidated": Invalidated,
}


class Event(Model):
    protocol_version: ProtocolVersion = PROTOCOL
    run_id: Identifier
    seq: int = Field(ge=1)
    type: str
    timestamp: str
    payload: dict

    @model_validator(mode="after")
    def valid_payload(self):
        payload_type = PAYLOADS.get(self.type)
        if payload_type is None or self.type == "retrieval.notice" and self.protocol_version != RETRIEVAL_PROTOCOL:
            raise ValueError("Unknown event type")
        payload_type.model_validate(self.payload)
        return self

    def to_sse(self) -> str:
        return f"id: {self.seq}\nevent: {self.type}\ndata: {self.model_dump_json()}\n\n"
