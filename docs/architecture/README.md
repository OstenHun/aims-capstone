# 설계 개요와 개발 경계

> 요약: 구성요소의 담당·확장 위치와 목표 아키텍처를 안내합니다. Graph View PoC와 합성 근거 기반 Agent가 실행 가능하며 운영 구성·출시 지표는 설계 제안입니다. 폴더 구조 승인은 제품·배포 승인을 뜻하지 않습니다.

## 주제 색인

- [담당과 의존 관계](#담당과-의존-관계) · [목표 저장소 구조](#목표-저장소-구조)
- [배경](#왜-필요한가) · [시스템 구성](#시스템-안에서의-위치) · [범위](#이-저장소가-담당하는-것) · [비목표](#명시적인-비목표)
- [설계 원칙](#핵심-설계-원칙) · [근거 형태](#전달하는-근거의-형태) · [초기 검증 기준](#초기-검증-기준)
- [단계별 진행](#단계별-진행) · [다음 결정](#현재-상태와-다음-결정)

## 담당과 의존 관계


| 영역 | 책임 | 담당 |
|---|---|---|
| Graph View | 그래프 표시·선택·원문 왕복·Agent 결과 표현 | 이동훈 (`OstenHun`) |
| Agent | 질문 실행·취소·근거 응답 조율; 합성 조회와 Qdrant 원문 검색 | 이동훈 (`OstenHun`) |
| ingestion | 원문 수집·정규화·검증·색인 단계 | 팀원 |
| 공통 계약 | 원문·정규화·조회·Agent 경계의 호환성 | 공동 검토 |
| Knowledge API / rag-mcp | 근거 조회와 읽기 전용 도구 경계 | 구현 담당 미정 |

Graph View와 Agent는 ingestion의 내부 구현에 직접 결합하지 않습니다.
어떤 계약을 통해 조회하고 권한·버전·취소를 전달할지는 SRS와 [공통 계약](../../contracts/README.md)에서 합의합니다.
데이터 저장소, 운영 인증, provider, 배포 토폴로지는 이번 폴더 정리로 결정하지 않습니다.

ingestion의 수집 소스·삭제·변경·권한·버전·실패 처리 책임은 두 담당자가 합의합니다.
별도 source-sync·normalizer 서비스 분리와 패키지 도구는 아직 결정하지 않았습니다.

## 현재와 예정

현재 실행 코드는 [PoC](../../prototype/aims-graph-view-agent/README.md)와
[합성 근거 기반 Agent](../../services/agent/README.md)입니다. Agent는 독립 CLI·서버 함수와
[실험용 HTTP/SSE·전체 취소](../development/agent-http.md)를 구현했습니다.
학회원 검색은 [수집 작업](../../services/ingestion/README.md)이 게시한 Qdrant 원문을 조회합니다. [클러스터 구성](../../deploy/qdrant/README.md)은 기존 회원 게이트웨이와 내부 저장소를 연결합니다. 제품 Agent의 확장은 [개발 안내](../development/product-agent.md)에서 확인합니다.
예정 경로는 아래 구조표에 표시합니다.
공통 계약의 하위 폴더와 최상위 contract 테스트·평가 runner도 실제 산출물이 생길 때 추가합니다.

[Notion PRD·SRS](../README.md#요구사항-정본) · [Agent 설계](agent.md) · [구조 결정 ADR](../adr/0001-repository-boundaries.md)

아래 내용은 기존 README의 설계안과 목표를 옮긴 것입니다. 현재 배포 상태나 달성 결과를 뜻하지 않으며,
제품 요구사항의 적용·승인 상태는 위 Notion 정본에서 확인합니다.

## 왜 필요한가

### Problem

AOLDA의 장애 기록, 런북, 아키텍처 문서, 회의록, 기술 학습 자료는 여러 Notion
페이지에 흩어져 있습니다. 운영 질문은 대개 정확한 문서 제목이 아니라 증상에서
시작하기 때문에, 키워드 검색만으로는 현재 유효한 근거를 안정적으로 찾기 어렵습니다.

### Agitation

신뢰할 수 있는 검색 경로가 없으면 장애 진단이 개인의 기억에 의존하고, 오래되거나
승인되지 않은 문서가 현재 정책처럼 사용될 수 있습니다. 담당자가 바뀔 때마다
결정 배경이 사라지며, 출처 없는 AI 답변은 이 문제를 더 빠르게 확산시킬 수 있습니다.

### Solution

AIMS Knowledge Infra는 승인된 원문을 단방향으로 동기화하고, 문서 상태·민감도·버전을
보존한 채 검색 인덱스와 지식 그래프로 구성합니다. 사용자는 읽기 전용 API와 MCP를
통해 허용된 근거만 검색하며, 답변은 인용·불확실성·추적 ID와 함께 제공됩니다.

## 시스템 안에서의 위치

```mermaid
flowchart LR
    subgraph Sources["Knowledge sources"]
        Notion["Notion<br/>approved pages"]
    end

    subgraph Ingestion["Ingestion plane"]
        Sync["Source Sync"]
        Normalize["Normalize & Validate"]
        SearchIndex["Search Indexer"]
        GraphBuild["Graph Builder"]
    end

    subgraph Stores["Versioned knowledge stores"]
        OpenSearch["OpenSearch<br/>lexical + vector"]
        Fuseki["Apache Jena Fuseki<br/>relationships"]
    end

    subgraph Serving["Knowledge plane"]
        API["Knowledge API<br/>policy boundary"]
        MCP["Read-only Knowledge MCP"]
    end

    subgraph Experience["AIMS experience"]
        Agent["AIMS Agent"]
        UI["OpenWebUI"]
        Member["AOLDA member"]
    end

    LLMGateway["Approved AOLDA LLM policy gateway<br/>stable alias + scoped key"]

    Notion --> Sync --> Normalize
    Normalize --> SearchIndex --> OpenSearch
    Normalize --> GraphBuild --> Fuseki
    OpenSearch --> API
    Fuseki --> API
    API --> MCP --> Agent --> UI --> Member
    Agent --> LLMGateway

    Identity["Identity / ACL"] -. authorize .-> API
    Observe["Metrics / traces / audit"] -. observe .-> Sync
    Observe -. observe .-> API
```

AIMS Agent는 승인된 AOLDA LLM 정책 게이트웨이를 안정적인 공개 모델 alias와
프로젝트 범위 키로 사용합니다. 이 Knowledge Infra 저장소는 provider 등록, 관리자
인증, 키 발급을 소유하지 않으며, 운영자가 검증해 전달한 inference 계약만 소비합니다.
내부 관리 URL과 credential 값은 이 공개 문서와 저장소에 기록하지 않습니다.

Knowledge API는 클라이언트와 저장소 사이의 정책 경계입니다. 권한 필터, 제한된 질의,
타임아웃과 성능 저하 처리, 검색·그래프 세대 일치, 근거 포맷을 이 계층에서 책임집니다.
MCP와 UI는 OpenSearch 또는 Fuseki에 직접 접근하지 않습니다.

## 이 저장소가 담당하는 것

- 승인된 Notion 페이지의 단방향 동기화와 변경·삭제 감지
- 문서 유형, 상태, 소유자, 시스템, 민감도 메타데이터 검증
- 안정적인 원문·블록·청크·관계 식별자와 버전 추적
- OpenSearch 기반 키워드·벡터 하이브리드 검색
- Apache Jena Fuseki 기반의 선택적 관계 탐색
- 권한이 적용된 읽기 전용 Knowledge API와 MCP 도구
- 인용, 충돌, 불확실성, 성능 저하 상태를 포함하는 근거 응답
- 재현 가능한 평가, 관측성, 세대 단위 배포와 롤백

## 명시적인 비목표

- OpenStack 명령, 서비스 재시작, 설정 변경 등 인프라 조작
- Notion 원문 자동 수정
- 전체 워크스페이스의 무분별한 색인
- 클라이언트의 직접 SPARQL 업데이트 또는 OpenSearch 질의
- 근거가 없거나 권한이 없는 질문에 대한 추측성 답변
- 검색 품질이 입증되기 전의 대규모 온톨로지와 그래프 UI 구축

## 핵심 설계 원칙

| 원칙 | 적용 방식 |
|---|---|
| Evidence over fluency | 모든 주요 주장에 원문 구간과 버전이 연결됩니다. |
| Read-only before action | 첫 릴리스는 검색과 탐색만 허용합니다. |
| Authorization before retrieval | 생성 후 필터링이 아니라 검색 전에 ACL을 적용합니다. |
| Versioned and reversible | 검색 인덱스와 그래프를 같은 세대로 활성화하고 이전 세대로 롤백합니다. |
| Fail closed | 권한 확인 실패 시 검색을 거부합니다. |
| Degrade explicitly | 일부 저장소 장애 시 축소 동작과 누락 구성요소를 응답에 표시합니다. |
| Measure before claiming | 동일한 데이터셋과 환경에서 기준선 대비 개선을 검증합니다. |

## 목표 저장소 구조

2026-09-16 사용자가 승인한 공동 개발 경계입니다. `예정` 위치는 구현·계약 결정 후
생성하며, 빈 서비스나 승인되지 않은 schema를 미리 구현하지 않습니다. 개인 허브 없이
이 저장소의 소스와 합성 fixture만으로 PoC를 실행합니다.

```text
.
├─ docs/                  # architecture/, adr/, development/
├─ contracts/             # 정본·검토 안내; source/, normalized/, knowledge-api/, agent/ 예정
├─ services/
│  ├─ ingestion/          # Notion 변경 감시·완료 문서 게시 및 철회
│  ├─ agent/              # 질문 실행·Qdrant 원문 조회·합성 시연
│  ├─ knowledge-api/      # 예정, 구현 담당 미정
│  └─ rag-mcp/            # 예정, 구현 담당 미정
├─ prototype/aims-graph-view-agent/  # 실행 코드: frontend/backend/contracts/fixtures
├─ tests/                 # contract/ 예정, integration/ 선택적 개인자료 검사
├─ evaluation/            # 평가 경계 안내; fixtures/, runners/ 예정
├─ scripts/               # 문서 검증 도구와 자체 테스트
└─ deploy/                # qdrant/ 클러스터 배포 구성
```

각 서비스는 처음에는 한 프로세스로 배포될 수 있지만 입력·출력 계약, 재시도 책임,
지표는 분리합니다. 런타임 분리는 실제 부하와 장애 격리 요구가 확인된 뒤 결정합니다.

일반 단위 테스트는 각 컴포넌트 옆에 유지합니다. PoC의 Pydantic 모델 → 생성 JSON
관계는 그대로이며, [공통 계약](../../contracts/README.md)의 중복 정본으로 복사하지 않습니다.
고정응답 PoC backend를 운영 Agent로 간주하지 않습니다. 실제 데이터·개인 문서·설치
환경은 추적 대상에서 제외합니다. [개발 안내](../development/README.md)를 따릅니다.

## 전달하는 근거의 형태

모든 청크, 관계, 인용은 최소한 다음 계보를 유지합니다.

```json
{
  "evidence_id": "stable-evidence-id",
  "source_id": "notion-page-id",
  "source_version": "edited-at+content-hash",
  "generation": "ingestion-release-id",
  "document_status": "Approved",
  "sensitivity": "Member",
  "retrieval_method": "lexical|vector|graph",
  "url": "source-deep-link"
}
```

이를 통해 “어떤 답을 냈는가”뿐 아니라 “누가, 어느 세대에서, 어떤 원문을 근거로
보았는가”까지 재현할 수 있습니다.

## 초기 검증 기준

아래 값은 기준선 측정 후 확정할 초기 출시 목표입니다.

| 영역 | 목표 |
|---|---:|
| 평가 데이터셋 | 40문항 이상: 사실 20, 관계 10, 답변 불가·권한 10 |
| 검색 품질 | Recall@5 ≥ 85% |
| 인용 품질 | Citation precision ≥ 90% |
| 답변 근거 일치 | Evidence agreement ≥ 85% |
| 안전한 답변 보류 | Abstention accuracy ≥ 90% |
| 검색 지연 | p95 ≤ 1.5초 |
| 전체 응답 지연 | p95 ≤ 15초, p99 ≤ 30초 |
| 내부 동시 사용자 20명 | 성공률 ≥ 98% |
| 권한 격리 | 교차 역할 누출 0/100 |
| 추적성 | Correlation ID 적용률 100% |
| 복구 | RPO ≤ 24시간, RTO ≤ 2시간 |

## 단계별 진행

1. **M0 — Evidence & baseline**
   실제 배포 구성, 소스 범위, 권한 정책, 현재 품질과 지연을 기록합니다.
2. **M1 — Contracts**
   원문·정규화 문서·근거 응답 스키마와 읽기 전용 API/MCP 계약을 확정합니다.
3. **M2 — Ingestion**
   멱등 동기화, 검증·격리, 삭제·ACL 우선 반영, 세대 단위 색인을 구현합니다.
4. **M3 — Retrieval MVP**
   OpenSearch 하이브리드 검색과 인용·답변 보류를 golden set으로 검증합니다.
5. **M4 — Relationship-aware knowledge**
   측정 가능한 개선이 있는 대표 관계 질의에 한해 Fuseki 경로를 추가합니다.
6. **M5 — Reliability & operations**
   장애 주입, 부하·메모리 시험, 백업·복원, 관측성과 롤백을 검증합니다.

## 현재 상태와 다음 결정

현재 게이트는 `ready_for_design`입니다. 구현 전 다음 항목을 확정하거나 실제 환경에서
검증해야 합니다.

- OpenSearch + Fuseki 단계형 아키텍처 승인
- 색인 가능한 Notion 범위와 문서 상태·민감도 정책
- 사용자 역할과 권한 실패 시 동작
- 저장소·배포 환경·스키마 변경 승인자
- golden set과 기준선 측정 환경

결정은 ADR로 남기고, 품질 개선 주장은 동일한 커밋·데이터셋·부하 프로필에서 반복
측정한 결과로만 인정합니다.
