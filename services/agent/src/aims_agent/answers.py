"""모델의 근거 선택을 검증한다. 답변 문장과 인용은 서버가 구성한다."""
from typing import Literal, Protocol

from pydantic import Field, ValidationError

from .models import Evidence, Identifier, Model


class GatewayFailure(Exception):
    """외부 오류 원문 대신 실행에 전달할 공개 코드만 보유한다."""

    def __init__(self, code: Literal[
        "dependency_unavailable", "timeout", "invalid_model_output", "denied_or_unavailable",
    ] = "dependency_unavailable"):
        self.code = code


class AnswerEvidence(Model):
    evidence_id: Identifier
    excerpt: str = Field(min_length=1, max_length=2000)


class AnswerInput(Model):
    question: str = Field(min_length=1, max_length=1000)
    evidence: tuple[AnswerEvidence, ...] = Field(min_length=1, max_length=4)


class AnswerSelection(Model):
    evidence_ids: list[Identifier] = Field(min_length=1, max_length=4)


class AnswerGateway(Protocol):
    async def select(self, context: AnswerInput) -> object:
        """검증 전 JSON 후보를 반환한다. 실행·권한·도구 선택은 서버가 맡는다."""
        ...


def selected_evidence(raw: object, evidence: list[Evidence]) -> list[Evidence]:
    """없는 근거·중복·자유 문장을 거절하고 검증된 원문만 선택한다."""
    try:
        selection = AnswerSelection.model_validate(raw)
    except ValidationError:
        raise GatewayFailure("invalid_model_output") from None
    by_id = {item.evidence_id: item for item in evidence}
    ids = selection.evidence_ids
    if len(set(ids)) != len(ids) or any(item not in by_id for item in ids):
        raise GatewayFailure("invalid_model_output")
    return [by_id[item] for item in ids]
