# AIMS: 동아리 프로젝트 기록을 지도와 질문으로 찾기

> 요약: 2026-2 미디어프로젝트 18조 최종 제출 소스코드다. 동아리 AOLDA의 Notion 기록을 조직 지도로 펼쳐 보고, 질문하면 근거 문서를 인용해 답한다. 동아리 비공개 저장소에서 내부 정보를 걸러 옮기고, 가짜 기록으로 도는 시연 모드를 더했다.

## 왜 만들었나

동아리 AOLDA의 프로젝트 기록은 Notion에 쌓인다. 기획서, 회의록, 최종 블로깅이 팀스페이스마다 흩어져 있고, 실제 서비스 기준 문서가 약 700건이다. 제목이 "0417 회의"처럼 짧은 문서가 많아, 새로 들어온 부원은 "이 프로젝트는 왜 이 기술을 골랐지?"를 찾으려면 문서를 하나씩 열어 봐야 했다.

AIMS는 이 기록을 두 가지 방법으로 찾게 한다.

- **지도로 따라가기:** 조직 → 활동 공간 → 프로젝트 → 문서 순서로 펼친다. 프로젝트마다 배경·기술·구조·운영·결과·방향 6개 항목 요약이 붙고, 요약의 문장마다 근거 문서가 연결된다.
- **질문하기:** 궁금한 것을 물으면 부원이 볼 수 있는 문서 안에서 찾아 답하고, 답의 문장마다 원문 구간을 인용한다. 근거가 없으면 지어내지 않고 찾지 못했다고 답한다.

## 화면

아래 화면은 [시연 모드](#직접-실행해-보기-시연-모드)의 **지어낸 기록**으로 찍었다. 실제 동아리 기록은 보여 줄 수 없어서다.

![조직 지도 첫 화면: 개발팀·인프라팀·운영지원팀·임원진·디자인팀과 각 활동 공간](docs/images/demo-map.png)

*첫 화면. 조직과 활동 공간에서 시작해 누를 때마다 프로젝트와 문서가 펼쳐진다.*

![질문 답변 화면: GPU 예약 시스템 질문에 0417 회의의 결정 문장을 인용해 답하고, 지도가 그 문서로 이동한 모습](docs/images/demo-answer.png)

*질문하면 근거 문장을 인용해 답하고, 지도가 인용한 문서로 이동한다. 위쪽 노드는 프로젝트의 6개 항목이다.*

## 시스템 구조

![AIMS 시스템 구조도: 동아리 Notion → 수집기 CronJob → Qdrant, 6개 항목 요약 작업 → Qdrant, AIMS 웹 → 부원 로그인 게이트웨이 → AIMS 질문 서버 → Qdrant, 수집기와 질문 서버 → LiteLLM 게이트웨이](docs/images/aims-system.svg)

| 구성 | 하는 일 | 코드 |
|---|---|---|
| 수집기 CronJob | Notion에서 바뀐 문서만 5분마다 읽고, 새벽에 전체를 대조한다. 비밀번호·토큰 같은 자격 증명은 조각으로 나누기 전에 `[가림]`으로 바꾼다. 본문이 같으면 임베딩 없이 문서 정보만 고친다. | [services/ingestion](services/ingestion/README.md) |
| Qdrant | 문서 정보(프로젝트·상태·기록일자·열람 범위)와 본문 조각의 벡터를 저장한다. | [deploy/qdrant](deploy/qdrant/README.md) |
| 6개 항목 요약 작업 | 프로젝트마다 문서를 골라 6개 항목을 쓰게 하고, 문장마다 인용한 구절이 원문에 실제로 있는지 검사한 것만 저장한다. | [project_nodes.py](services/agent/src/aims_agent/project_nodes.py) |
| AIMS 질문 서버 | 조직 지도를 만들고, 질문을 받아 검색·근거 확인·답변을 SSE로 보낸다. 모든 조회는 부원의 열람 범위로 거른다. | [services/agent](services/agent/README.md) |
| 부원 로그인 게이트웨이 | 부원인지 확인한 뒤 부원 식별자를 헤더로 넘긴다. 서버는 공유 비밀값으로 게이트웨이를 확인한다. | [member_retrieval.py](services/agent/src/aims_agent/member_retrieval.py) |
| LiteLLM 게이트웨이 | 동아리 클러스터의 모델 게이트웨이. 임베딩과 답변 문장 작성에 쓴다. | |
| AIMS 웹 | Next.js 정적 화면. 지도 탐색, 질문, 인용 근거 확인을 한 화면에서 한다. | [services/web](services/web/README.md) |

전부 동아리 테스트 클러스터(Kubernetes)에서 돈다. 배포 구성은 [deploy/qdrant](deploy/qdrant/README.md)에 있다.

## 질문 하나가 처리되는 순서

1. 웹이 질문을 보내면 서버가 부원과 열람 범위를 확인한다.
2. 지도에서 고른 프로젝트·문서가 있으면 그 안에서 먼저 찾고, 없으면 볼 수 있는 문서 전체에서 찾는다. 뜻 검색과 키워드 검색 순위를 함께 쓴다.
3. 찾은 구간과 앞뒤 블록을 모아 근거를 최대 4개 고른다. 여러 문서를 모아 달라는 질문은 검색어를 늘려 문서당 한 구간씩 고른다.
4. 모델에 보내기 전에 근거가 지금도 같은 버전으로 공개돼 있는지 다시 확인한다.
5. 모델이 쓴 문장마다 근거 번호와 원문 구절이 실제 발췌에 있는지 검사한다.
6. 게시 직전에 근거를 한 번 더 확인한다. 하나라도 바뀌었으면 답을 버린다.
7. 웹은 답과 인용을 보여 주고, 인용을 누르면 지도에서 그 문서로 이동한다.

## 기술 스택

| 영역 | 사용 기술 |
|---|---|
| 질문 서버 | Python 3.11+, FastAPI, Uvicorn, SSE |
| 수집기 | Python, Notion API, Kubernetes CronJob |
| 검색 | Qdrant(뜻 벡터 + 키워드 보조 컬렉션, RRF 결합) |
| 모델 | LiteLLM 게이트웨이(임베딩, 답변) |
| 웹 | Next.js 정적 출력, React, TypeScript, Cytoscape.js |
| 배포 | 동아리 Kubernetes 테스트 클러스터, Kustomize |
| 검증 | pytest, ruff, Vitest, ESLint, 문서 링크 검사 |

## 팀과 역할

| 담당 | 맡은 부분 |
|---|---|
| 이동훈 ([OstenHun](https://github.com/OstenHun)) | 질문 서버, 웹 화면과 지도, 6개 항목 요약, 배포 |
| 팀원 | Notion 수집기 |

공통 계약과 통합 경계는 함께 검토했다. 팀원의 이름과 계정은 공개본에서 뺐다.

## 직접 실행해 보기: 시연 모드

실제 동아리 문서 없이, 지어낸 동아리 기록 23건으로 제품 화면 전체를 써 볼 수 있다. 조직 지도 → 프로젝트 → 6개 항목 → 근거 문서 → 질문 → 인용 답변까지 실제 서비스와 같은 코드로 돈다. 로그인·Qdrant·모델 키가 필요 없다. Python 3.11 이상과 Node 22.13 이상의 22.x 또는 24 이상이 필요하다.

```powershell
cd services/web
npm ci
npm run build
cd ../agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[http,llm]"
.\.venv\Scripts\python.exe -m aims_agent.server --demo --port 8001 --web ../web/out
```

브라우저에서 `http://127.0.0.1:8001`을 연다. 빈 답변 칸의 추천 질문 "GPU 예약 시스템에서 접속 권한은 어떻게 줘?"를 누르면 위 화면과 같은 답이 나온다. macOS·Linux에서는 `.venv/bin/python`을 쓴다. 자세한 동작은 [시연 모드](services/agent/README.md#시연-모드)에 있다.

### CLI 데모와 테스트

합성 자료로 질문 서버의 CLI 데모와 테스트를 돌려 볼 수 있다.

```powershell
cd services/agent
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m aims_agent "합성 테스트 프로젝트는 무엇을 검증하나요?"
.\.venv\Scripts\python.exe -m pytest
```

웹 테스트는 `services/web`에서 `npm test`로 돌린다.

## 시연 서버

실제 서비스는 동아리 내부망의 테스트 클러스터에서 돌고 있다. 동아리 회원들의 실제 Notion 기록을 보여 주는 서비스라, 접속 주소는 공개하지 못하는 점 양해 부탁드린다. 동작 모습은 카페 글의 시연 영상을 참고해 주시면 된다.

직접 써 보고 싶은 분은 카페 글 댓글이나 이 저장소의 Issue로 연락 주시면 따로 안내드린다. 실제 자료 없이 같은 화면을 띄워 보려면 위의 [시연 모드](#직접-실행해-보기-시연-모드)를 실행하면 된다.

## 저장소 구성

| 보고 싶은 것 | 위치 |
|---|---|
| 질문 서버(지도·검색·인용 답변·시연 모드) | [services/agent](services/agent/README.md) |
| Notion 수집기(바뀐 문서만 갱신, 자격 증명 가림) | [services/ingestion](services/ingestion/README.md) |
| 웹 화면(Next.js) | [services/web](services/web/README.md) |
| 테스트 클러스터 배포 구성(Kubernetes) | [deploy/qdrant](deploy/qdrant/README.md) |
| 설계 경계와 결정 기록 | [docs/architecture](docs/architecture/README.md), [docs/adr](docs/adr/0001-repository-boundaries.md) |
| 초기 Graph View PoC(참고용 보관본) | [prototype/aims-graph-view-agent](prototype/aims-graph-view-agent/README.md) |

## 이 저장소에서 뺀 것

- 커밋 이력. 비공개 저장소의 이력에는 회의 맥락과 내부 링크가 섞여 있어 현재 코드만 옮겼다.
- 동아리 Notion·Plane·Figma 링크, 팀원(수집기 담당) 이름과 계정, 내부 회의·PoC 문서를 정리한 개발 메모. 링크 자리에는 `(동아리 내부 문서)`라고 적었다.
- 실제 Notion 데이터 소스·페이지 ID와 실제 문서 제목. 설정과 테스트에는 가짜 ID와 예시 제목을 넣었다.
- 이미지 배포 워크플로와 리뷰어 지정 파일. 동아리 조직의 패키지 저장소와 계정에 묶여 있다.
- 실제 Notion 문서, 접속 키, 클러스터 Secret. 다만 수집기는 동아리 Notion 템플릿의 섹션 제목과 작성 안내 문구를 걸러 내야 해서, 그 템플릿 문구는 코드와 테스트에 남아 있다.

문서 안의 `github.com/Aolda/aolda-aims-knowledge-infra` 링크는 비공개 원본 저장소라 외부에서는 열리지 않는다.

## AI 활용

설계 결정과 방향은 팀이 정했다. 코드 작성·리뷰·테스트에 AI 코딩 도구(Claude Code, Codex)를 썼고, 테스트와 다른 모델의 코드 리뷰로 결과를 확인했다.

---

이하는 원본 저장소의 안내다.

## AIMS Knowledge Infra

> 요약: AIMS의 공동 개발 저장소다. 제품은 `services/`의 질문 서버·Notion 수집기·웹이고, `prototype/`은 초기 Graph View PoC를 참고용으로 보관한다. 아래에서 작업에 맞는 시작점을 고른다.

흩어진 AOLDA의 운영 지식을 출처와 권한이 보존된 근거로 연결하는 읽기 전용 지식 인프라를 개발합니다.

## 작업별 시작점

| 하려는 일 | 먼저 읽을 문서 |
|---|---|
| 질문 서버(Agent) 실행·개발 | [질문 서버](services/agent/README.md) |
| 실제 자료 없이 전체 흐름 체험 | [시연 모드](services/agent/README.md#시연-모드) |
| 지도·질문 화면(제품 웹) | [제품 웹 실행과 편집](services/web/README.md) |
| Notion 수집 | [수집기](services/ingestion/README.md) |
| 테스트 클러스터 배포·원본 추가 | [클러스터 내부 검색](deploy/qdrant/README.md) |
| 제품 코드 수정 위치·다음 개발 순서 | [제품 Agent 개발 안내](docs/development/product-agent.md) |
| 초기 PoC 참고 | [Graph View Agent PoC](prototype/aims-graph-view-agent/README.md)(보관용, [개발 안내](docs/development/README.md)) |
| 실제 Agent·ingestion 설계 | [구성요소 담당과 설계 경계](docs/architecture/README.md#담당과-의존-관계) |
| 공통 계약 변경 | [계약 정본과 변경 절차](contracts/README.md) |
| 기여·리뷰 | [기여 안내](CONTRIBUTING.md) |
| PRD·SRS 또는 다른 문서 찾기 | [문서 색인](docs/README.md) |

해당 문서의 요약과 필요한 절을 읽고 관련 코드·테스트로 이동합니다. 저장소 전체를 순서대로 읽을 필요는 없습니다.
`package-lock.json`, 생성 계약 JSON, fixture 원문은 의존성·계약·데이터를 변경하거나 오류를 조사할 때 확인합니다.

## 현재 구현과 설계 범위

- 제품 코드: [services](services/README.md). 질문 서버는 학회원 지도(조직 → 활동 공간 → 프로젝트 → 문서)와 Notion 검색·인용 답변을 부원별 열람 범위로 제공하고, 수집기는 Notion 데이터 소스를 Qdrant에 게시·갱신·철회하며, 제품 웹이 이를 보여 줍니다. 학회원 모드는 앞단 게이트웨이가 넣는 부원 헤더로 신원을 확인하고, 답변 승인 파일을 주면 LiteLLM으로 인용 답변을 만듭니다. 로그인 화면은 아직 없습니다(로컬 개인 대화 모드는 Basic 로그인과 선택적 LLM 답변을 지원).
- 초기 PoC: [Graph View Agent PoC](prototype/aims-graph-view-agent/README.md). 합성 자료로 화면과 흐름을 시험한 참고용 보관본입니다. 제품 코드는 이것을 가져다 쓰지 않으며 CI도 `prototype/`과 그 의존 파일이 바뀔 때만 검사합니다.
- 실제 자료·개인 문서·설치 환경은 Git 밖에 둡니다. [개인 로컬 데이터](docs/development/local-data.md)는 명시적으로 설정할 때만 사용합니다.

목표 아키텍처·비목표·설계 원칙·출시 지표는 [설계 개요](docs/architecture/README.md),
폴더별 현재·예정 상태는 [저장소 구조](docs/architecture/README.md#목표-저장소-구조)에 있습니다.
구조 결정은 [ADR-0001](docs/adr/0001-repository-boundaries.md)에 기록되어 있습니다.

## 관련 프로젝트

- [AOLDA GitHub Organization](https://github.com/Aolda)
- [AIMS Knowledge Infra](https://github.com/Aolda/aolda-aims-knowledge-infra)
