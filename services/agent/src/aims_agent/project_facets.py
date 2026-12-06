"""The six common facets of a development project, in their fixed order (design requirement DR-02)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Facet:
    id: str
    label: str
    question: str  # what the facet answers; also the search query
    sections: frozenset[str]  # template sections that answer it first


FACETS = (
    Facet("background", "배경과 목표", "이 프로젝트를 시작한 배경, 해결하려는 문제와 목표",
          frozenset({"초기 기획서", "TL;DR", "BRIEF"})),
    Facet("technology", "기술과 선택 이유", "사용한 기술 스택과 그 기술을 고른 이유, 비교한 대안",
          frozenset({"결정 사항", "회의 안건"})),
    Facet("architecture", "구조와 주요 기능", "시스템 구조와 구성 요소, 주요 기능",
          frozenset({"작업 요약", "TL;DR"})),
    Facet("operations", "현재 상태와 운영", "지금 진행 상태, 배포와 운영 방법, 남은 문제",
          frozenset({"활동 진행과정", "작업 요약"})),
    Facet("outcomes", "결과와 배운 점", "프로젝트 결과와 성과, 회고에서 배운 점과 아쉬운 점",
          frozenset({"활동회고"})),
    Facet("direction", "앞으로의 방향", "앞으로의 계획, 다음 단계와 개선 방향",
          frozenset({"결정 사항", "활동회고"})),
)
FACET_IDS = tuple(facet.id for facet in FACETS)
# What a sentence reports: something done or true now, something decided for later, or an idea.
STANCES = ("결과", "계획", "제안")
