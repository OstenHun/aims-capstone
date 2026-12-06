# 제품 웹: 그래프 탐색과 Agent 답변

> 요약: 기존 지도에서 합성 답변과 인용을 탐색한다. 로컬 개인 대화에서는 서버가 질문을 실행하고 문답과 초안을 저장한다. 다른 대화에서 돌아오거나 새로고침하면 저장된 이력을 확인할 수 있다.

## 주제 색인

- [실행](#실행) · [위치와 연결 방식](#위치와-연결-방식) · [편집할 위치](#편집할-위치)
- [개인 대화와 질문 초안](#개인-대화와-질문-초안)
- [그래프와 Agent의 경계](#그래프와-agent의-경계) · [선별한 PoC UI](#선별한-poc-ui)
- [답변과 취소의 의미](#답변과-취소의-의미) · [검증](#검증) · [남은 범위](#남은-범위)
- [추천안 02의 첫 흐름](#추천안-02의-첫-흐름)

## 추천안 02의 첫 흐름

2026-10-18 로컬 합성 구현: 전체 지도 → AMS 펼치기 → 기술과 선택 이유 → **AMS에서 Thanos를 선택한 이유는?** → 답변 인용 → 오른쪽 근거 상세 → 대화 및 인용 전 탐색 복귀를 지원한다.

`graph/presentation.ts`가 조직 안내와 AMS 여섯 분류를 화면 전용 `view:` ID로 표시한다. 이 ID는 서버 snapshot·질문 맥락·출처 계약에 들어가지 않는다. 상위 노드의 모델 위치를 유지하며 펼침·접힘·인용 복귀를 처리한다. 기술 외 다섯 항목은 미연결이며 실제 자료가 있는 것처럼 표시하지 않는다. 기존 서버 노드·관계는 검색 목록에서 계속 선택할 수 있다.

`SingleQuestionThread.tsx`는 assistant-ui ExternalStoreRuntime과 메시지 primitive로 현재 질문·완전한 답변 부분만 표시한다. 입력·IME·전송·취소와 실행 소유권은 기존 `AgentPanel`·run controller에 남는다. 상세 전환은 실행을 unmount하지 않으며, 취소·무효화 때 adapter의 갱신보다 먼저 현재 유효한 답변만 표시한다. 여러 문답·대화 목록·보관·영속 저장은 포함하지 않는다.

Noto Sans KR Variable을 패키지에서 자체 호스팅한다. 대화 본문·입력 14/22px, 제목 18/26px 및 4/8/12/16/20px 간격을 CSS 공통 토큰으로 연결했다. Figma 추천안 `443:14359`의 Fluentd·Docker 예시와 달리 기존 합성 Thanos 자료를 사용한다. E1은 `synthetic-evidence-retention`의 화면 별칭이다. 근거 상세에는 서버가 제공한 식별자·버전·범위와 노드 요약을 표시하며 원문 제목·발췌·URL은 미연결로 안내한다.

## 부원용 Notion 지도

회원 게이트웨이 뒤의 서버(`--qdrant`)에서는 지도가 디자인 시안의 조직 → 활동 공간 → 프로젝트 → 문서 순서로 펼쳐진다. 첫 화면은 Aolda와 다섯 부서, 부서별 활동 공간이다. 활동 공간을 누르면 프로젝트가, 프로젝트를 누르면 문서가 기록일자 최신순으로 60건씩 나온다. 활동 공간과 Notion 데이터 소스의 대응은 Agent의 `policy/organization.json`이 정한다.

문서 노드에 마우스를 올리거나 검색 결과·선택 상세를 보면 `프로젝트 · 기록일자 · 상태 — 본문 첫 부분`이 나온다. "0315 회의"처럼 짧은 제목은 지도에 기록일자를 붙인다.

열어 둔 탭이 보이는 동안 60초마다 지도 세대를 확인한다. Notion 수집으로 문서가 바뀌었으면 펼친 활동 공간·프로젝트, 선택, 화면 위치를 유지한 채 새 목록으로 바꾸고 "Notion에서 바뀐 내용을 지도에 반영했습니다."를 알린다. 답변을 만드는 중이거나 답변 근거 문서를 보는 중에는 다음 확인으로 미룬다.

## 실행

### 개인 대화와 질문 초안

개인 대화를 켜면 제품 화면 상단에 **개인 대화**가 나타난다. 대화를 만들고 초안을 작성한 뒤 목록이나 새 대화로 이동하면 저장을 먼저 확인한다. 같은 대화를 다시 열거나 저장 후 새로고침하면 초안을 불러온다. 보관하면 모든 창에서 쓰기가 차단된다. 보관함에서 복원하거나 삭제할 수 있다. 탭을 닫기 전에는 **초안 저장**을 누른다. 대화가 삭제되거나 접근 권한을 잃으면 화면에서 해당 대화 내용을 지운다.

아래 PowerShell 명령은 웹 빌드 후 저장소 루트에서 실행한다. 전용 로컬 키는 암호 관리자에서 영문·숫자 32자 이상으로 생성하고 재실행할 때 같은 키를 사용한다. 브라우저 로그인 이름은 `aims`, 암호는 이 전용 키다. 키를 바꾸면 별도 대화 공간이 열린다. DB는 정적 파일 경로 밖의 개인 폴더에 둔다.

```powershell
$env:AIMS_CONVERSATION_KEY = Read-Host '로컬 데모 전용 키' -MaskInput
$draftDirectory = Join-Path $env:LOCALAPPDATA 'AIMS-local'
New-Item -ItemType Directory -Force $draftDirectory | Out-Null
./services/agent/.venv/Scripts/python.exe -m aims_agent.server --web services/web/out --conversation-db (Join-Path $draftDirectory 'conversations.sqlite3')
```

`http://127.0.0.1:8001/conversations/`에서 대화 A를 만들고 **AMS에서 Thanos를 선택한 이유는?** 를 전송한다. 서버가 기존 합성 원문에서 인용 범위를 확인한 뒤 답변을 저장한다. 대화 B로 이동하거나 탭을 닫은 뒤 A를 다시 열면 저장된 문답을 읽는다. 진행 중인 실행은 상태를 주기적으로 조회한다. 보관은 이미 접수한 실행을 유지하며, 삭제는 이력과 늦은 저장을 함께 차단한다.

이 로컬 프로필은 DB 옆 `.worker` 파일에 배타 잠금을 잡는다. 같은 DB를 쓰는 두 번째 서버는 기동할 수 없다. 정상 종료 시 진행 중인 실행을 중단으로 기록하고, 비정상 종료로 남은 실행은 다음 기동 때 정리한다. DB에는 문답과 초안이 평문으로 저장되므로 시연용 예시를 입력한다. 지원하는 검색 범위는 전체 합성 자료다. A17 이벤트 재구독, 로그아웃, 팀 SSO·원문 ACL, 실제 검색·모델 및 지도 상태 저장은 후속 범위다.

**SQLite를 선택한 이유.** 개인 대화와 초안이 이미 같은 파일에 있다. 질문을 접수할 때 소유자·초안 버전을 확인하고, 실행을 등록하고, 전송한 초안만 비우는 일을 한 트랜잭션으로 묶을 수 있다. 브라우저나 서버 메모리에만 두면 탭 종료 후 결과 저장과 서버 재시작 뒤 복원을 함께 보장하기 어렵다. 한 PC의 시연에는 별도 DB 서비스를 설치할 필요가 없다. 운영에서 여러 인스턴스가 작업을 나누거나 동시 쓰기·복구 목표가 달라지면 PostgreSQL과 작업 큐 구성을 다시 비교한다.

승인된 일반 대화 모델을 연결한 서버는 개인 대화에서 **일반 대화**와 전송하는 내용의 범위를 표시한다. 이전 화면과 현재 서버의 답변 방식이 다르면 작성한 초안을 유지하고 새 안내를 보여 준다. 로컬 서버 설정은 [Agent의 로컬 일반 대화 안내](../agent/README.md#로컬-일반-대화)를 따른다.

### 기본 설치와 합성 답변 실행

Node 24, Python 3.11 이상을 사용한다. 아래는 저장소 루트에서 실행하는 PowerShell 명령이다.
Agent 환경이 이미 있으면 생성·설치를 반복할 필요가 없다. 외부 모델 키는 필요하지 않다.

```powershell
python -m venv services/agent/.venv
./services/agent/.venv/Scripts/python.exe -m pip install -e 'services/agent[test]'
Set-Location services/web
npm ci
npm run build
Set-Location ../..
./services/agent/.venv/Scripts/python.exe -m aims_agent.server --port 8001 --web services/web/out
```

브라우저에서 `http://127.0.0.1:8001/`을 열고 예시 질문을 선택하거나 직접 입력한다.
예시: **AMS에서 Thanos를 선택한 이유는?** 또는 노드를 고르고 **선택한 항목의 근거를 알려줘.** 모르는 질문은 근거 없음으로 답변을 보류한다.
Enter로 보내고 Shift+Enter로 줄을 바꾼다. 한 화면에 현재 질문 하나를 표시하며,
새 질문은 이전 실행을 취소하고 답변·인용과 경로 강조를 비운다. 그래프의 선택·필터·위치는 유지한다.
대화 기록을 저장하는 기능은 없다.

**자료 새로고침**은 실행을 취소하고 현재 답변·선택·탐색을 비운 뒤 공유 자료를 다시 읽는다.
새 질문과 달리 그래프 자체를 교체하는 동작이다. 이전 실행 결과는 새 자료에 적용하지 않는다.

### 합성 탐색에서 후속 질문하기

같은 서버 명령에 `--retrieval-demo`를 추가하고 `http://127.0.0.1:8001/?retrieval=1`을 연다.
예를 들어 **테스트**를 입력해 확인 질문을 받은 뒤 **목표는?**으로 범위를 좁힌다.
서버는 응답 전송을 정상적으로 끝낸 뒤 탐색 경로를 반영한다. 지도 선택과 근거 상세는 질문의 탐색 범위와 독립적이다.
경로는 서버 메모리에 유지된다. 30분 동안 사용하지 않았거나 서버가 재시작되면 **새 대화**로 다시 시작한다.
사용자당 16개, 서버 전체 128개 한도에 도달하면 현재 사용자의 비활성 대화 중 가장 오래된 대화를 비우고 새 대화를 연다.
대화에 접근할 수 없으면 지도 권한을 다시 확인한다. 접근이 확인된 지도에서 새 대화를 열 수 있다.
지도를 읽는 동안에는 질문을 작성할 수 있고, 읽기가 끝난 뒤에 전송할 수 있다. 지도 조회에 실패해도 합성 질문은 가능하다.
이 모드는 합성 자료를 사용한다. 팀 검색 공급자가 따를 요청과 응답은 [원문 조회 경계](../agent/route-retrieval.md)에 있다.

화면 수정 후 `npm run build`를 다시 실행하면 같은 서버에서 새 빌드를 읽는다. 브라우저를 새로고침한다.
`npm run dev`는 3000 포트의 **화면 편집용 미리보기**다. 이 주소에는 Agent API가 없다.
질문·취소 검증은 반드시 위 정적 빌드와 8001 포트에서 수행한다. `next start`는 사용하지 않는다.
Linux에서는 Python 실행 경로를 `services/agent/.venv/bin/python`으로 바꾼다.

## 위치와 연결 방식

`services/web`은 실제 실행 가능한 제품 UI를 Agent와 나란히 관리하는 위치다.
기존 Next.js·React·CSS와 AOLDA 탐색 화면의 점 배경·노드 의미 색상·선택 카드·패널 표현을 사용한다.
넓은 화면은 왼쪽 그래프와 오른쪽 답변·인용·입력, 좁은 화면은 그래프 다음 Agent 순서다.
인용은 답변 바로 아래에 두어 질문 입력창 때문에 근거가 밀려나지 않게 한다.

Next의 정적 export를 [Agent 서버](../agent/src/aims_agent/server.py)의 명시적 `--web` 옵션으로 마운트한다.
API 경로를 먼저 등록하고 정적 경로를 마지막에 붙인다. 기본 CLI·API-only 서버는 그대로 실행할 수 있다.
브라우저는 같은 출처의 `/experimental/graph`, `/experimental/agent/runs`와 전체 취소 경로에 요청한다.
별도 relay·프록시·CORS·upstream 설정·신뢰 헤더가 없으며 기존 loopback·Host·Origin 검사를 유지한다.
이 선택은 로컬 합성 데모의 연결 방식이며 배포 토폴로지 결정은 아니다.

계약 정본은 [models.py](../agent/src/aims_agent/models.py), HTTP·인증·취소 명세는
[Agent HTTP 안내](../../docs/development/agent-http.md)다. 기본 실행은 `aims.agent.synthetic.v0`을 사용한다.
선택형 합성 탐색에서는 `aims.agent.retrieval.v1`을 사용한다.
코드를 수정하기 전 [웹 작업 지침](AGENTS.md)도 확인한다.

## 편집할 위치

| 파일 | 책임 |
|---|---|
| [AgentWorkspace.tsx](components/AgentWorkspace.tsx) | 공유 snapshot·선택 맥락·테마·권한/버전 실패 처리 |
| [GraphPanel.tsx](components/GraphPanel.tsx) | 검색·선택·필터·탐색 저장·인용 경로 이동과 복구 |
| [GraphCanvas.tsx](components/GraphCanvas.tsx) | 단일 Cytoscape 렌더러·노드/관계 선택·viewport·테마 갱신 |
| [그래프 타입](graph/types.ts)·[검색](graph/exploration.ts) | Agent 계약과 독립적인 노드·관계·선택·탐색 형태와 검색 |
| [snapshot.ts](graph/snapshot.ts)·[graph.ts](lib/graph.ts) | 인증된 snapshot 조회·schema·출처 전체 일치와 인용 대상 판정 |
| [AgentPanel.tsx](components/AgentPanel.tsx) | 입력·키보드·초점·현재 실행 소유·상태와 답변 표시 |
| [References.tsx](components/References.tsx) | 실제 받은 claim의 evidence ID와 citation 버전·위치 표시 |
| [globals.css](app/globals.css) | 기존 AOLDA 색상, 간격, 좁은 화면, focus·reduced motion |
| [sse.ts](lib/sse.ts) | fatal UTF-8 decoding, 줄/프레임 분할, comment·CRLF, 프레임 상한 |
| [protocol.ts](lib/protocol.ts) | 정확한 envelope·payload·SSE id/type·run ID·취소 응답 검사 |
| [run-state.ts](lib/run-state.ts) | 순번·이벤트 전이·answer/bundle/generation·claim/part/citation 연결 검사 |
| [transport.ts](lib/transport.ts) | 같은 출처 POST와 별도 전체 취소 요청, HTTP 오류 처리 |
| [run.ts](lib/run.ts) | 한 요청의 수명, 즉시 게시 차단, EOF·timeout·취소 경합, 구독 해제 |

UI는 모델 텍스트와 질문을 React 일반 텍스트로 렌더링한다. HTML·Markdown 실행이나 링크 추측은 없다.
답변과 인용 데이터는 실행 메모리에만 두며 로그·브라우저 저장소에 저장하지 않는다.

## 그래프와 Agent의 경계

정본은 서버의 [synthetic.json](../agent/src/aims_agent/fixtures/synthetic.json) 하나다.
9개 노드·7개 관계, 합성 AMS 원문 3개 블록과 evidence→graph target 매핑을 함께 관리한다.
웹 런타임에는 별도 예시 데이터나 실패 시 fallback이 없다. 기존 CLI 검증 질문과 발췌는 같은 pack에 보존하며,
그 근거에는 AMS 경로를 억지로 붙이지 않는다.

- `GET /experimental/graph?thread_id=synthetic-thread`로 인증된 `aims.graph.synthetic.v0` snapshot을 받는다. 실패 시 재조회 안내를 표시한다.
- 선택한 노드·관계의 `kind/id/dataset_id/generation`만 `graph_context`로 보낸다. 제목·본문·권한은 보내지 않는다. 서버가 현재 snapshot과 선택 ID를 검증하고 그 항목에 연결된 근거에서만 찾는다.
- 입력 위에는 다음 질문의 맥락, 질문 말풍선에는 제출 당시의 맥락을 표시한다. 실행 중 다른 항목을 골라도 기존 요청은 바뀌지 않는다.
- 현재 조회는 등록된 예시 질문과 맥락 질문의 정확한 일치만 지원한다. 일반 자연어 검색·자유 생성 품질을 의미하지 않는다.
- 답변 본문과 인용 카드의 버튼은 answer의 generation 및 evidence/source/version/block/start/end가 snapshot과 모두 일치할 때만 활성화한다. 인용 클릭 시 관련 노드·관계를 강조하고 필요한 관계 필터를 열어 경로를 보여준다.
- 답변 게시 전에 제출 당시 snapshot의 세대와 알려진 인용 binding도 대조한다. 선택 맥락이 있으면 모든 인용이 그 선택에 연결돼야 한다. 불일치는 버튼 비활성화에 그치지 않고 답변과 공유 그래프를 폐기한다.
- **인용 전 탐색으로 돌아가기**는 첫 인용 클릭 전 선택·필터·검색·viewport를 복구한다. 별도로 저장한 탐색을 덮어쓰지 않는다.
- `graph.noop(preserve_view)`는 자동 그래프 명령을 보내지 않는 기존 SSE 동작이다. `no_graph_context` 표식은 호환성을 위해 유지하며 입력 맥락이 없다는 UI 의미로 사용하지 않는다. 그래프 이동은 인용을 누른 사용자가 명시적으로 시작한다.

`AgentWorkspace`가 snapshot과 선택을 공유하고 `GraphPanel`이 탐색/인용 복구를, `GraphCanvas`가 렌더러를 소유한다.
`AgentPanel`은 현재 실행과 답변·인용을 소유한다. 취소·새 질문·무효화·연결 오류는 답변과 인용 강조를 폐기하되
화면 위치를 자동 복구하지 않는다. `denied_or_unavailable`, `invalid_generation`, `invalid_provenance` 또는
인증·접근 HTTP 오류가 확인되면 공유 그래프와 선택도 폐기하고 명시적 재조회를 요구한다.
이 모의 철회 처리는 운영 환경의 실시간 권한 철회 전달을 구현한 것이 아니다.

권한·버전 오류가 오면 대기 중인 graph 조회도 폐기한다. 새로고침은 이전 실행 구독을 끊고 서버 취소를 요청한다.
정상 취소는 그래프를 보존하지만 `result.invalidated` 뒤 terminal 없이 연결이 끊기면 원인을 확인할 수 없어 graph도 재조회한다.
근거 없음·충돌·부분 조회 실패는 서로 다른 보류 안내를 표시하며 접근 불가 자료의 존재나 개수는 표시하지 않는다.

노드나 관계 선택은 화면을 이동하지 않는다. **선택 확대**와 **전체 보기**로 명시적으로 이동한다.
관계 필터는 선만 숨기고 노드는 유지하며, 숨겨진 관계의 선택은 해제한다.
**탐색 저장 / 이전 탐색**은 선택·관계 필터·검색어·viewport 한 벌을 메모리에 저장·복구한다.
새로고침 뒤에는 남지 않는다. 테마 변경은 렌더러를 다시 만들지 않고 현재 상태를 유지한다.
키보드 사용자는 검색 목록에서 선택하고, 지도에 초점을 두면 방향키로 이동·Escape로 선택 해제한다.
지도 확대와 맞춤 이동에는 260ms 애니메이션을 사용한다. 운영체제에서 동작 줄이기를 켜면 즉시 이동한다. 저장한 위치를 복원할 때도 즉시 이동한다.

## 선별한 PoC UI

| 가져온 부분 | 제품에서의 처리 |
|---|---|
| `graph/fixture.ts`의 9개 노드·7개 관계 | 서버의 [공유 합성 pack](../agent/src/aims_agent/fixtures/synthetic.json)으로 이동. 관계 구조와 모아 배치한 위치를 보존하고 출처·인용 대상을 연결 |
| `diagramStyle.ts`와 의미 색상 | [카드 표현](graph/diagramStyle.ts)·[색상](graph/colors.ts)으로 분리. [외부 코드 고지](THIRD_PARTY_NOTICES.md) 보존 |
| Cytoscape의 선택 카드·점 배경·직접 탐색 흐름 | 제품 [GraphCanvas](components/GraphCanvas.tsx)와 [GraphPanel](components/GraphPanel.tsx)에 필요한 기능만 구현 |

PoC 전체 폴더·G6 비교 렌더러·벤치마크·snapshot loader·mock planner·resolver·`aims.agent.v1` parser는
제품 런타임에 포함하지 않는다. 제품은 자체 기본 실행·합성 탐색 계약을 사용하며 PoC 경로를 import하지 않는다.
공유 합성 graph 계약은 제품 내부 실험 계약이며 운영 Knowledge API 계약으로 승인된 것은 아니다.

## 답변과 취소의 의미

- 현재 `answer.delta` 하나는 인용이 연결된 완전한 답변 부분이다. 토큰 조각으로 취급하지 않는다. `part_index`는 0부터 연속이고 최대 4개다.
- 받은 부분만 임시 표시하고 해당 claim의 인용만 표시한다. `answer.completed`는 답변 부분 수를 확인하는 단계이며 전체 성공은 아니다.
- `run.completed` 뒤 정상 EOF까지 확인해야 완료한다. `result.invalidated`, 잘못된 이벤트, terminal 전 EOF, 연결 오류는 부분 답변과 인용을 폐기한다. terminal 뒤 데이터 이벤트도 오류다.
- 취소 클릭은 답변·인용을 즉시 비우고 이후 게시를 차단한다. ID가 아직 없으면 헤더를 기다린 뒤 서버 취소를 요청한다. 정상 스트림은 제어 이벤트와 EOF까지 읽는다.
- 취소 HTTP 202는 접수일 뿐 완료가 아니다. 실제 `run.cancelled`를 확인하면 취소 완료로 표시한다. 완료가 먼저 확정된 경우에는 서버가 이미 종료됐음을 따로 안내한다.
- 취소 오류와 연결 종료로 결과를 모르면 확인하지 못했다고 표시한다. 새 질문·unmount는 구독을 끊고 이전 요청의 취소·정리를 계속한다. 브라우저 자체 종료에서는 서버 disconnect 처리가 이어지며 UI가 확인을 보장하지 않는다.
- 자동 재시도·재연결·replay·mock fallback은 없다. 실패 후 사용자가 다시 질문한다.
- 프레임 최대 64 KiB, 한 응답 최대 512 KiB, 순번 최대 64, 전체 수신 35초, 취소 HTTP 5초를 제한한다. 실제 Agent 실행 예산은 별도다.

인용에는 현재 제목·URL·원문 조회 API가 없다. 수신한 `evidence_id`, `source_id`, `source_version`,
`block_id`, `[start, end)`와 일치하는 그래프 경로를 표시한다. 원문을 열었거나 사용자 측에서 원문을 검증했다고 표현하지 않는다.

## 검증

웹 폴더에서:

```powershell
npm test
npm run typecheck
npm run lint
npm run build
npx playwright install chromium
npm run test:browser
```

브라우저 검사는 Python Agent 환경이 설치되어 있어야 한다. 기본 경로는 형제 `agent/.venv`다.
다른 Python은 `AIMS_TEST_PYTHON`, 이미 설치된 Chromium은 `AIMS_TEST_CHROMIUM` 절대 경로로 지정할 수 있다.
검사마다 임시 loopback 포트의 실제 Agent를 띄우고 종료하며 활성 run·공급자 작업 0개를 확인한다.
HTTP 응답을 mock으로 대체하지 않는다. 화면 증거는 무시되는 `artifacts/`에 저장한다.

저장소 루트에서 계약 예제의 최신 여부와 Agent 회귀를 확인한다.

```powershell
./services/agent/.venv/Scripts/python.exe services/web/tests/export_wire.py --check
./services/agent/.venv/Scripts/python.exe -m pytest -c services/agent/pyproject.toml services/agent/tests
./services/agent/.venv/Scripts/python.exe -m ruff check services/agent services/web/tests
./services/agent/.venv/Scripts/python.exe -m pip check
python -B scripts/check_docs.py --orphans
```

계약 변경 시 `export_wire.py`를 `--check` 없이 실행해 실제 Python 이벤트에서 [wire.json](tests/wire.json)을
생성한다. [graph-wire.json](tests/graph-wire.json)은 같은 Python 공급자의 snapshot·선택 요청·근거 묶음·원문·SSE를 함께 생성한다.
실행 ID·답변 ID·시각만 고정하며 소비자 검증 변경과 함께 검토한다.
CI는 [제품 웹 검사](../../.github/workflows/product-web-checks.yml)에 정의한다.

2026-10-15 로컬 검증: Node 24.13.0, npm 11.19.1, Python 3.14.7, Next 16.3.5,
FastAPI 0.141.1, Starlette 1.8.0. 새 Node/Python 환경에서 설치했다.

- 웹 단위·계약·경합·탐색 116개, Agent 전체 246개 통과. 타입·lint·정적 빌드·Python 의존성 검사 통과.
- 실제 Chromium 7개 시나리오: 정상·무근거, 조회/모델 대기 취소, ID 전 취소, 부분 답변 취소, 권한 철회 후 무효화, terminal 전 EOF. 정상 서버와 테스트 전용 지연 공급자·ASGI gate를 구분했다.
- Aside 브라우저에서도 실제 정상 질문과 완료·인용을 확인했다. Chromium으로 키보드 전송·취소·초점·390px 폭·일반 텍스트 렌더링·새 질문을 검사하고 데스크톱/모바일 스크린샷을 확인했다.
- 공유 자료 연결 후 실제 Chromium 7개 시나리오에서 맥락 질문·노드/관계 인용 이동·숨긴 관계 표시·인용 전 탐색 복구·취소·권한 철회 시 그래프 폐기를 확인했다. 캔버스 클릭, 필터, 저장 복구, 테마 변경, 좁은 화면도 검사했다. Codex 미리보기에서도 그래프 옆 실제 Agent 답변·인용을 확인했다.
- Figma MCP로 작업 파일(내부 Figma)을 생성하고 빈 파일과 폰트를 확인했다. Starter 호출 한도로 프레임 작성이 차단되어 **편집 가능한 시안·Figma 비교는 미완료**다. 파일은 빈 상태이며 디자인 정본으로 사용하지 않는다. 구현은 기존 탐색 화면과 런타임 검증을 기준으로 했다.
- `npm audit`는 기존 Next·sharp·source-map-js와 lint의 braces 의존 경로에 7개 경고(critical 1, high 6)를 보고했다. Cytoscape 경고는 없었다. 이번 그래프 변경에서는 해당 버전을 갱신하지 않았으며 배포 전 별도 조치가 필요하다.
- 정상 단위 테스트가 실제 브라우저 검사를 대신하지 않으며, 로컬 통과가 원격 CI 실행 결과를 뜻하지 않는다. 이번 작업은 push·PR·배포를 수행하지 않았다.

2026-10-15 후속 로컬 검증에서는 Agent 260개, 웹 124개, 실제 Chrome 기반 Chromium 브라우저 11개 시나리오를 통과했다.
브라우저 검사는 설치된 `AIMS_TEST_CHROMIUM`을 지정해 격리된 headless 프로필에서 실행했다.
새로고침 중 실행 취소, 선택 없는 질문에서 오래된 graph 차단, 충돌·부분 결과 안내를 추가했다.
정상 질문·인용 경로 이동·탐색 복구·키보드·390px 화면·취소·무효화·단절도 다시 확인했다.
Python lint·의존성, 웹 타입·lint·정적 빌드, Python 생성 예제 일치, 문서 37개 링크 검사를 통과했다.
화면 증거는 무시되는 `artifacts/refresh-completed.png`, `stale-graph-rejected.png`, `answer-mobile.png`에 있다.
작은 상태·동작 변경으로 기존 화면을 유지했고 새로운 Figma 편집·비교는 수행하지 않았다.

## 남은 범위

원문 열기, 실제 조회 파이프라인·MCP, 운영 신원·권한 철회 전달, AMS 근거의 외부 LLM 허용, Agent의 자동 Graph 명령,
배포·proxy·부하·브라우저 간 호환성 검증은 후속 작업이다. 이번 앱은 로컬 합성 연결 단계다.
PoC 탐색 화면과 resolver는 기존 실험용으로 남아 있으며 이 제품 웹에서 연결하지 않는다.
