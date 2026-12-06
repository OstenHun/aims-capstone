# 가이드 전용 원문 조회 경계

> 요약: route_and_retrieve 가이드 v0.1의 요청·다섯 응답 상태를 별도 모델로 표현하고 공급자를 주입해 호출한다. 오프라인 시나리오 검증 단계이며 실제 자료 검색·인증·제품 실행 연결은 후속이다.

## 목적과 선택

기존 `KnowledgePort`와 합성 `EvidenceBundle`은 원문·식별자 검증 조건이 다르다. 가이드 응답을 그 모델에 맞추면 없는 정보를 보충하거나 기존 검증을 약화해야 하므로 별도 모델을 둔다. 현재 Pydantic을 재사용하며 새 의존성은 추가하지 않는다.

호출은 동기 Python 함수 한 번으로 끝낸다. 실제 공급자의 전달 방식이 정해지기 전 HTTP 서비스·DB·설정 계층을 만들지 않는다. 나중에 비동기 전송이 필요하면 그 수명·취소 조건과 함께 연결 방식을 검토한다.

## 호출 흐름

[`route_retrieval.py`](src/aims_agent/route_retrieval.py)의 `RetrievalRequest`에 `question`, `context.summary`, `context.latest_user_prompt`, `decisions`를 넣는다. 첫 호출의 요약은 `""`, 경로는 `[]`다. question은 공백뿐인 문자열을 거절하지만 원래 공백을 제거해 저장하지 않는다.

```python
from aims_agent.route_retrieval import (
    FakeRouteRetrievalProvider, RetrievalRequest, RetrievalResult,
    route_and_retrieve,
)

request = RetrievalRequest.model_validate({
    "question": "백업 근거를 찾아줘",
    "context": {"summary": "", "latest_user_prompt": "백업 근거를 찾아줘"},
    "decisions": [],
})
scenario = RetrievalResult.model_validate({
    "status": "no_results", "is_context_persist": False,
    "selected_node_id": "backup", "decisions": ["backup"],
    "documents": [], "clarification_question": None, "error": None,
})
result = route_and_retrieve(request, provider=FakeRouteRetrievalProvider(scenario))
# 후속 요청에는 갱신한 질문·대화 맥락과 result.decisions를 명시해 전달한다.
```

공급자에는 요청의 복사본을 전달하며 결과도 새로 형식 검사해 반환한다. 호출자·공급자·다른 호출의 중첩 데이터가 서로 변경되지 않도록 한다. 가짜 공급자는 생성 시 받은 결과만 반환한다. 질문을 해석하거나 이동 경로를 계산하지 않는다.

## 상태와 검증 책임

| 상태 | 호출자 처리 |
|---|---|
| `ok` | 실제 공급자가 반환한 원문을 근거로 사용하고 출처를 표시한다. 후속 요청에 반환 경로를 넣는다. |
| `needs_clarification` | 확인 질문을 사용자에게 묻고 맥락을 갱신한다. |
| `no_match` | 이동 후보에 맞도록 질문·대상을 구체화한다. |
| `no_results` | 현재 범위의 검색 결과가 없다. 자료 전체가 없다고 단정하지 않는다. |
| `error` | 오류 코드·메시지에 따라 경로 수정·재시도를 결정한다. |

모든 응답 필드는 필수다. 없는 목록은 `[]`, 선택 값은 `None`이다. `ok` 외 상태의 documents, 오류 외 상태의 error, 명확화 외 상태의 clarification_question을 거절한다. 맥락 판단의 `None`은 오류에서만 허용한다. 공급자의 Python 예외는 그대로 전달하며 임의 오류 코드나 자동 재시도로 바꾸지 않는다.

문자열 ID에 UUID·해시 조건을 붙이지 않는다. source_url은 `None`을 허용하며 원문 content·source_revision·저장소별 JSON source_locator를 그대로 보존한다. 형식 검사 통과는 실제 원문·버전·권한이 맞다는 증거가 아니다.

맥락 유지/초기화, 직계 하위 노드 하나 선택, 말단에서 이동 없이 조회, 검색 범위 제한, 경로 관계·권한, 원문 버전·위치 일치는 실제 공급자의 책임이다. 이 모듈은 그래프와 원문 저장소가 없어 이를 검사하거나 성공으로 꾸미지 않는다. 제품 runner·기존 합성 검증·대화 저장·시연 runtime은 변경하지 않는다.

## 확인

Agent 폴더에서 `python -m pytest tests/test_route_retrieval.py`와 `python -m ruff check src tests`를 실행한다. 다섯 상태, 잘못된 타입/누락, 원문 보존, 맥락 전환·말단 표본, 후속 경로 전달, 호출 간 격리를 확인한다. 실제 공급자·Notion·LLM·HTTP 연동 검증은 포함하지 않는다.
