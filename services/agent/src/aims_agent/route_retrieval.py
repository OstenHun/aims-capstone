"""Guide v0.1 wire models and an offline, explicitly injected call boundary.

These models check shape, not graph relationships, permissions or source truth.
The existing synthetic KnowledgePort and product runner are separate contracts.
"""

from typing import Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, JsonValue, field_validator, model_validator


class RetrievalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RetrievalContext(RetrievalModel):
    summary: str
    latest_user_prompt: str


class RetrievalRequest(RetrievalModel):
    question: str
    context: RetrievalContext
    decisions: list[str]

    @field_validator("question")
    @classmethod
    def question_is_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("question must not be blank")
        return value


class RetrievedDocument(RetrievalModel):
    source_id: str
    title: str
    content: str
    source_url: str | None
    source_revision: str
    source_locator: dict[str, JsonValue]
    matched_summary_ids: list[str]


class RetrievalError(RetrievalModel):
    code: str
    message: str


class RetrievalResult(RetrievalModel):
    # Nullable fields are required: a serialized response always includes them.
    status: Literal["ok", "needs_clarification", "no_match", "no_results", "error"]
    is_context_persist: bool | None
    selected_node_id: str | None
    decisions: list[str]
    documents: list[RetrievedDocument]
    clarification_question: str | None
    error: RetrievalError | None

    @model_validator(mode="after")
    def status_fields_agree(self) -> Self:
        if self.status != "ok" and self.documents:
            raise ValueError("only ok may include documents")
        if (self.status == "error") != (self.error is not None):
            raise ValueError("error details are required only for error")
        if self.status != "error" and self.is_context_persist is None:
            raise ValueError("context judgment may be null only on error")
        if self.status == "needs_clarification":
            if not self.clarification_question or not self.clarification_question.strip():
                raise ValueError("needs_clarification requires a question")
        elif self.clarification_question is not None:
            raise ValueError("clarification_question is only for needs_clarification")
        return self


class RouteRetrievalProvider(Protocol):
    def route_and_retrieve(self, request: RetrievalRequest) -> RetrievalResult: ...


def route_and_retrieve(
    request: RetrievalRequest, *, provider: RouteRetrievalProvider
) -> RetrievalResult:
    """Call once with an isolated request and return a validated result snapshot.

    The caller explicitly passes result.decisions in a later request. No history,
    retries, network transport or conversion to synthetic evidence is implicit.
    Provider exceptions propagate; no invented error code masks their cause.
    """
    provider_request = RetrievalRequest.model_validate(request.model_dump())
    result = provider.route_and_retrieve(provider_request)
    return RetrievalResult.model_validate(result.model_dump())


class FakeRouteRetrievalProvider:
    """Return a caller-supplied scenario; do not simulate routing or source checks."""

    def __init__(self, result: RetrievalResult) -> None:
        self._result = RetrievalResult.model_validate(result.model_dump())

    def route_and_retrieve(self, request: RetrievalRequest) -> RetrievalResult:
        return RetrievalResult.model_validate(self._result.model_dump())
