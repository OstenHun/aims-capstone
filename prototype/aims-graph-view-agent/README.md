# AIMS Graph View Agent PoC

> 요약: Phase 1 사용자 경험을 고정 데이터로 검증하는 독립 PoC입니다. 실행·모드·검증 경로를 안내하며 실제 검색·LLM·인증·배포는 범위 밖입니다. PoC 계약은 운영 계약의 승인을 대신하지 않습니다.

상태: 공유 저장소의 로컬 탐색 PoC · 제품 정본의 승인·운영 구현을 대신하지 않음.

## 주제 색인

- [로컬 실행과 모드](#로컬-실행) · [설치·실행·검증 명령](../../docs/development/README.md)
- [백엔드 동작](backend/README.md) · [프런트엔드 동작](frontend/README.md)
- [검증 흐름](#검증하는-흐름) · [고정 fixture 팩](fixtures/README.md) · [fixture 실행·인계](fixtures/EXECUTION_GUIDE.md) · [폴더](#폴더) · [PoC SSE 순서](#canonical-sse-순서)
- [과거 검증 기록](#2026-08-19-검증-결과) · [범위 밖](#범위-밖)

8월 18일 회의에서 정한 Phase 1 사용자 경험을 고정 입력으로 탐색합니다. 이 PoC는 제품 PRD·SRS의 승인이나 운영 Agent 승격을 대신하지 않습니다. 요구사항은 [Notion PRD·SRS 색인](../../docs/README.md#요구사항-정본)에서 확인합니다.

## 검증하는 흐름

1. 사용자가 `AMS에서 Thanos를 왜 도입했어?`라고 질문합니다.
2. 백엔드가 검증된 `graph.command` 또는 `graph.noop`을 먼저 전송합니다.
3. 프런트엔드는 관련 하위 그래프를 포커스하고 나머지 요소를 흐립니다.
4. 그래프 전환과 별개로 근거 기반 답변을 우측 패널에 스트리밍합니다.

```mermaid
flowchart LR
    User[질문] --> Frontend[Next.js + React]
    Frontend -->|POST /v1/agent/runs| API[FastAPI + Pydantic]
    API -->|SSE: graph.command first| Adapter[GraphAdapter]
    Adapter --> Cytoscape[Cytoscape.js]
    Adapter --> G6[AntV G6]
    API -->|SSE: answer.delta| Chat[우측 질의 세션]
```

## 폴더

- `frontend/`: Next.js, TypeScript, `GraphAdapter`, Cytoscape/G6 비교 UI
- `backend/`: FastAPI, Pydantic 이벤트 스키마, deterministic fixture SSE
- `contracts/`: 백엔드 Pydantic 스키마에서 생성하고 drift test로 고정한 공유 JSON Schema
- `fixtures/`: `/explore`가 읽는 합성 Graph·출처 projection과 준비된 SRS AC-01~18 수용 시나리오

fixture 1.1.0은 노드·관계별 원문 근거, 권한 실패·철회 상태, 악성 입력과 원문 왕복 절차를 포함합니다. 준비 데이터·단위 검사와 실제 앱 수용 시험은 구분하며, 런타임 연결과 UI 실행 증거는 AIMS-15~17에서 확인합니다.

## 로컬 실행

[개발 안내](../../docs/development/README.md#합성-poc-실행)에서 backend와 frontend를 설치·실행합니다.
`/explore`는 로컬 Graph·출처 projection, `/`는 SSE 데모, `/benchmark`는 렌더러 성능 실험입니다.
실제 자료는 [개인 로컬 데이터 설정](../../docs/development/local-data.md)을 통해 명시적으로 선택합니다.

`/explore`의 답변 버튼 기반 합성 이벤트는 제한된 탐색 드라이버입니다. AC-01~18이 준비되어 있다는 사실은
전체 수용 시험을 실행·통과했다는 뜻이 아닙니다. `/`의 `auto`·`mock`·`live` 차이는
[프런트엔드 연결 모드](frontend/README.md#연결-모드)에서 확인합니다.

## Canonical SSE 순서

이벤트 순서·envelope·취소와 오류의 동작은 [backend wire contract](backend/README.md#wire-contract)에서 관리합니다.
모델의 부분 JSON이나 검증되지 않은 식별자는 브라우저로 보내지 않습니다.
[계약 원본·생성 안내](contracts/README.md)는 Pydantic과 생성 JSON의 관계를 설명합니다.

## 2026-08-19 검증 결과

2026-08-19 실측과 2026-09-15 로컬 탐색 상태는 이식 전 개인 작업공간의 역사적 참고 자료입니다. 이 저장소에서 다시 검증한 결과가 아니며, 렌더러 선택은 `Proposed` 상태이고 viewport별 성능 편차와 실제 자료·접근성 검증이 남았습니다.

당시 Google Drive 동기화 경로의 설치 실패는 비동기화 경로에서 같은 lockfile로 설치·검증해 우회했고, 불완전한 원본 `node_modules`를 제거했습니다. 현재 재현 절차는 [개발 안내](../../docs/development/README.md#재현성과-환경-문제)를 따릅니다.

## 범위 밖

- 실제 Notion/Fuseki/OpenSearch 적재 및 조회
- 실제 LLM 호출과 LiteLLM 자격증명
- 온톨로지 편집, 문서 쓰기, Voice 인터페이스
- production 인증·배포
