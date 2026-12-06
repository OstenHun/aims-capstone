"""Deterministic planning fixture with an explicit raw-output trust boundary."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .schemas import Citation, GraphCommandPayload, GraphNoopPayload, RunRequest


INTERNAL_TRACE_SENTINEL = "INTERNAL_MODEL_TRACE_MUST_NEVER_REACH_THE_WIRE"

THANOS_ANSWER = (
    "AMS는 Prometheus만으로는 장기간 메트릭을 보관하기 어렵고, "
    "학기 종료 후에도 추세를 분석해야 했기 때문에 Thanos를 도입했습니다. "
    "Thanos를 통해 메트릭을 장기 보관하고 AMS의 기간별 변화를 다시 조회할 수 있게 했습니다. "
    "이 답변은 PoC 검증을 위한 고정 fixture입니다."
)

INVALID_CONTEXT_ANSWER = (
    "요청한 그래프 세대 또는 화면의 그래프 ID가 현재 활성 fixture와 일치하지 않아 "
    "그래프를 변경하지 않았습니다. 최신 그래프를 다시 불러온 뒤 재시도해 주세요."
)

INVALID_COMMAND_ANSWER = (
    "그래프 명령이 현재 활성 그래프와 일치하지 않아 안전하게 실행하지 않았습니다. "
    "그래프 전체 보기를 유지합니다."
)

UNSUPPORTED_ANSWER = (
    "이 PoC는 ‘AMS에서 Thanos를 왜 도입했는가’ 질문만 고정 fixture로 지원합니다. "
    "그래프 전체 보기를 유지합니다."
)


@dataclass(frozen=True, slots=True)
class _RawModelDraft:
    """Untrusted model-shaped data that is never serialized by the HTTP layer."""

    command_arguments: Mapping[str, object]
    answer: object
    internal_trace: object


class _SafeAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=8_000)


class PlannedResponse(BaseModel):
    """Only this validated representation may leave the planner boundary."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=False)

    graph_action: GraphCommandPayload | GraphNoopPayload
    answer: str = Field(min_length=1, max_length=8_000)
    citations: list[Citation] = Field(default_factory=list, max_length=20)


class Planner(Protocol):
    async def plan(self, request: RunRequest) -> PlannedResponse:
        """Return a validated plan, or raise without leaking exception details."""


class DeterministicPlanner:
    """Recognizes the Thanos anchor and returns a repeatable vertical slice."""

    _QUESTION_MARKERS = ("thanos", "타노스")

    async def plan(self, request: RunRequest) -> PlannedResponse:
        normalized = request.question.casefold()
        if not any(marker in normalized for marker in self._QUESTION_MARKERS):
            return PlannedResponse(
                graph_action=GraphNoopPayload(reason="unsupported_question"),
                answer=UNSUPPORTED_ANSWER,
            )

        raw_draft = self._fixture_model_draft()
        return self._validate_raw_draft(raw_draft)

    @staticmethod
    def _fixture_model_draft() -> _RawModelDraft:
        # This deliberately resembles a tool-call payload.  It must cross the
        # Pydantic boundary below before any field can be emitted to a client.
        return _RawModelDraft(
            command_arguments={
                "command_id": "cb2b17d2-6748-55bf-9f25-a484fc33bb5c",
                "op": "focus_subgraph",
                "targets": {
                    "node_ids": [
                        "project-ams",
                        "decision-metrics-retention",
                        "technology-thanos",
                        "rationale-long-term-retention",
                        "document-ams-final-report",
                    ],
                    "edge_ids": [
                        "ams-decision",
                        "decision-thanos",
                        "thanos-rationale",
                        "rationale-document",
                    ],
                },
                "relation_types": [
                    "HAS_DECISION",
                    "SELECTED_TECHNOLOGY",
                    "EXPLAINED_BY",
                    "DOCUMENTED_IN",
                ],
                "view": {"fit": "targets", "padding_px": 48},
                "emphasis": {
                    "dim_others": True,
                    "hide_unrelated_edges": True,
                },
                "transition": {"duration_ms": 600},
                "fallback": "show_overview",
            },
            answer=THANOS_ANSWER,
            internal_trace=INTERNAL_TRACE_SENTINEL,
        )

    @staticmethod
    def _validate_raw_draft(raw_draft: _RawModelDraft) -> PlannedResponse:
        try:
            command = GraphCommandPayload.model_validate(raw_draft.command_arguments)
            safe_answer = _SafeAnswer.model_validate({"text": raw_draft.answer})
        except ValidationError:
            return PlannedResponse(
                graph_action=GraphNoopPayload(reason="invalid_planner_command"),
                answer=INVALID_COMMAND_ANSWER,
            )

        return PlannedResponse(
            graph_action=command,
            answer=safe_answer.text,
            citations=[
                Citation(
                    source_id="fixture:ams-final-report",
                    title="AMS final report (deterministic PoC fixture)",
                )
            ],
        )


def deterministic_command_id() -> UUID:
    """Expose the fixture ID for contract tests without exposing raw drafts."""

    return UUID("cb2b17d2-6748-55bf-9f25-a484fc33bb5c")
