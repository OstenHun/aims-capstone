# AIMS Graph View Agent — frontend PoC

> 요약: 기존 SSE 데모와 AIMS-15 로컬 그래프 탐색의 실행·검증을 안내합니다. 실제 자료는 명시적으로 선택하며 G6 채택·운영 스택·검색·LLM 품질 승인은 범위 밖입니다.

## 주제 색인

- [실행](#실행) · [AIMS-15 탐색](#aims-15-탐색) · [연결 모드](#연결-모드)
- [계약](#canonical-agent-contract) · [그래프와 adapter](#그래프-fixture와-adapter) · [Benchmark](#benchmark) · [범위](#범위와-다음-단계)

Next.js/React/TypeScript로 만든 Phase 1 검증용 프런트엔드입니다. 왼쪽 지식 그래프와 오른쪽 agent chat을 한 화면에 배치하고, canonical POST+SSE 계약에서 받은 `focus_subgraph` 명령을 렌더러 독립 adapter로 실행합니다.

## 실행

설치·서버 실행·테스트·타입 검사·빌드 명령은 [개발 안내](../../../docs/development/README.md)에 있습니다.
주요 직접 의존성은 Next.js 16.4.2, React 19.1.1, TypeScript 5.9.2이며,
정확한 버전은 [package.json](package.json), 전체 설치 버전과 무결성은 `package-lock.json`에서 관리합니다.

Next 린트의 중첩·순환 입력 방어는 [공유 braces 패치](../../../services/web/vendor/braces/README.md)를 재사용합니다. frontend 폴더만 복사하지 말고 저장소 전체에서 설치합니다.

## AIMS-15 탐색

[합성 PoC 실행](../../../docs/development/README.md#합성-poc-실행)으로 두 서버를 시작합니다.

`http://127.0.0.1:3000/explore`에서 자료와 renderer를 선택합니다. 기본은 합성/Cytoscape이며 합성 fixture의 Graph·출처 projection은 `/v1/local/*`에서 읽습니다. 실제 자료는 백엔드가 `AIMS_LOCAL_DATASETS=1` 및 절대 `AIMS_LOCAL_DATASET_PATH`로 명시적으로 허용한 경우에만 열립니다. `/v1/local/*` 서버 route는 loopback·same-origin 요청과 loopback upstream만 허용합니다. 자료는 정적 파일이나 client bundle에 넣지 않습니다. 배포하지 마세요.

노드·관계 선택, 관계 필터, pan/zoom, 근거 원문 확인, 탐색 저장·복원을 제공합니다. 합성 모의 이벤트는 답변 조각을 버튼으로 전달하는 제한된 드라이버이며 전체 SSE·ACL 통합은 AIMS-16 후속입니다. AC-01~18은 준비된 수용 시나리오로, 이 화면이 전체 수용 시험을 실행·통과했다는 주장이 아닙니다. 원문 링크는 합성 로컬 resolver 또는 운영자가 선택한 실제 자료의 페이지 수준 링크로 구분합니다.

넓은 화면은 왼쪽 그래프와 오른쪽 대화·근거를 기본 2열로 표시하고, 좁은 화면은 그래프 다음에 대화를 쌓습니다. 검색하면 지도 위에 결과 목록과 건수가 나타나며 지도의 전체 맥락은 유지합니다. 검색하지 않을 때도 `목록에서 찾기`로 키보드 탐색할 수 있습니다. 필터·내부 ID·viewport·데이터 세대는 `관계 필터 · 탐색 정보` 아래에 있습니다.

선택은 viewport를 유지하면서 지도 아래에 전체 제목·요약과 오른쪽 근거를 표시합니다. `선택 확대`만 선택 대상으로 확대하고, `선택 근거 보기`·`지도로 돌아가기`·인용의 `그래프에서 보기`는 해당 영역으로 스크롤과 키보드 초점을 옮깁니다. 관계 필터 때문에 예시 과업을 열 수 없으면 필요한 관계를 포함할지 안내합니다. renderer 전환 시 선택·필터·viewport를 가능한 범위에서 복원합니다.

오른쪽 `AIMS Assistant`는 현재 `AI 연결 전 · 탐색 데모` 상태입니다. 질문은 브라우저 로컬 메모이고 합성 fixture만 제한된 데모 응답을 만듭니다. OpenAI API, ChatGPT 개인 세션, Aside 구독 연결, 쿠키 재사용은 구현하지 않았으며 외부 전송도 없습니다. 실제 연결은 공급자·인증·데이터 전송 경계를 별도 결정한 뒤 서버 측 자격증명으로 추가해야 합니다.

이식 전 구현·검증 기록은 개인 작업공간의 역사적 참고 자료이며, 현재 저장소의 실행·통과 증거가 아닙니다.

## 연결 모드

다음 모드는 `/`의 SSE 데모에 적용됩니다. `/explore`의 제한된 모의 이벤트와 구분합니다.

기본 연결 방식은 `auto`입니다. 브라우저가 `POST /v1/agent/runs`에
네트워크 오류로 연결하지 못하거나 endpoint가 404/502/503/504를 반환하면 동일한
envelope와 event order를 사용하는 deterministic local mock으로 전환합니다. 인증,
요청 검증, 그 밖의 HTTP 오류와 SSE 응답을 받은 뒤의 malformed/partial protocol은
그대로 오류로 표시합니다. `mock`을 고르면 백엔드 없이도 항상 재현할 수 있고,
`live`는 모든 연결 실패를 그대로 표시합니다.

`AIMS_AGENT_BASE_URL`은 [next.config.ts](next.config.ts)가 읽는 서버 측 API origin입니다.
설정하면 브라우저의 `/v1/agent/*` 요청을 해당 origin으로 rewrite하며, 미설정 시 backend rewrite는 없습니다.
설정 예시는 [개발 안내](../../../docs/development/README.md#합성-poc-실행)에 있습니다.
`auto` fallback을 API 연결 성공으로 판단하지 말고 검증 시 모드를 기록합니다.

## Canonical agent contract

요청·SSE envelope·이벤트 순서와 취소 동작은 [backend wire contract](../backend/README.md#wire-contract)를 따릅니다.
계약 원본과 생성 절차는 [PoC 계약 안내](../contracts/README.md)에 있습니다.

[lib/protocol.ts](lib/protocol.ts)가 envelope와 `focus_subgraph` payload를 strict하게 검증하고,
[graph/runState.ts](graph/runState.ts)가 run ID, generation, sequence, event order를 방어합니다.

## 그래프 fixture와 adapter

`/explore`는 Archify Classic의 점 배경·원형 노드·선택 카드 구조에 AOLDA의 어두운/밝은 테마를 적용합니다.
[AOLDA 웹사이트](https://www.aoldacloud.com)의 파란색 강조와
[공식 디자인 시스템](https://github.com/Aolda/design-system/blob/main/packages/ui/src/styles/theme-aolda.css)을 기준으로,
밝은 테마의 기본색은 `#1572B8`, 어두운 테마의 버튼은 `#1A8EE5`, 텍스트·초점은 `#48A4EA`를 사용합니다.
노드 분류의 의미 색상은 유지합니다. 긴 원형 노드 제목은 두 줄로 줄이고 전체 제목은 목록·선택 요약·근거에서 확인합니다.
기본 `선택만 카드` 모드는 원형 노드 중 선택한 하나만 분류·제목·요약을 포함한 카드로
펼칩니다. 다른 노드·관계 선택 또는 선택 해제 시 이전 카드는 접히며 viewport는 유지합니다.
`모두 원형`·`모두 카드`도 선택할 수 있고 테마·노드 모양 변경 시 선택·필터·viewport를
복원합니다. 1,000노드 이상은 기존 LOD를 유지합니다. 두 adapter의 노드 표현은 공유하지만 연결선
라우팅은 각 renderer가 맡습니다. `/`와 `/benchmark`의 기존 표현과 비교는 유지합니다.
스타일 출처와 고지는 [외부 코드 고지](THIRD_PARTY_NOTICES.md)에 있습니다.
합성 자료의 [데스크톱·모바일 전후 화면](../../../docs/development/ui-aolda-explorer/README.md)도 함께 확인할 수 있습니다.
이는 UI 변경이며 실제 Agent·파이프라인·운영 인증 연동을 추가하지 않습니다.

기본 경로는 다음 의미를 가집니다.

`Project AMS → 장기 메트릭 저장소 선택 → Technology Thanos → 장기 보존 근거 → AMS 최종보고서`

- 기본 renderer: Cytoscape.js 3.34.1
- 비교 renderer: AntV G6 5.1.1
- 공통 `GraphAdapter`: focus/fit/highlight/dim/filter/reset/cancel
- 새 명령은 진행 중 명령을 supersede하며, 사용자의 pointer 조작은 animation을 cancel합니다.
- `prefers-reduced-motion`이면 전환 시간을 0으로 만듭니다.
- 모든 target node가 없고 fallback이 `show_overview`이면 전체 그래프로 복귀합니다.

## Benchmark

`/benchmark`는 고정 seed로 아래 fixture를 생성합니다.

- 300 nodes / 900 edges
- 1,000 nodes / 3,000 edges
- 5,000 nodes / 15,000 edges

브라우저별 initial render, command-to-first-change, animation completion, requestAnimationFrame 기반 approximate FPS/long frames를 측정합니다. 표의 PoC target은 승인 기준 후보이고, measured는 현재 브라우저 세션에서 얻은 값입니다. 백그라운드 탭, DevTools, GPU/절전 모드가 결과에 영향을 주므로 배포 환경 확정 전 동일 장비에서 여러 번 측정해야 합니다.

1,000 nodes / 3,000 edges의 확정 interaction 기준은 command-to-first-change ≤100 ms, approximate FPS ≥50입니다. 5,000/15,000의 1차 gate는 브라우저 탭이 freeze/crash하지 않고 initial render와 명령을 끝내는 것이며, 수치는 탐색 지표로 별도 기록합니다.

1,000개 이상에서는 두 adapter가 label·arrow를 제한하는 동일 LOD 정책을 사용합니다. Chrome 151 headless 1440×900의 Cytoscape.js M 5회는 첫 변화 중앙값 7.2ms(6.2–8.5), 약 50.6fps(50.6–50.7)였고 L은 무충돌이었습니다. G6는 M 첫 변화 183.6ms와 frame 목표 미달이었습니다. 이 결과에 따라 Phase 1 기본 renderer는 Cytoscape.js로 좁혔습니다. 1600×1000 integration smoke는 FPS 목표를 1/3회만 통과했으므로 viewport별 반복 p95·실데이터·접근성 검증 전 ADR 상태는 `Proposed`입니다.

같은 페이지의 `100회 reduced-motion replay`는 명령 100개를 순차 재생하고 실패 수, 전후 DOM descendant 수, 지원 브라우저의 JS heap delta를 기록합니다. 이는 누수 징후를 찾는 smoke 검증이며 정밀 heap 판정은 아닙니다.

## 범위와 다음 단계

이 폴더는 client-side PoC입니다. 사용자 인증, graph snapshot API, 서버 저장, telemetry, 실제 LLM planning은 포함하지 않습니다. 다음 단계는 실제 graph snapshot으로 label 밀도와 node/edge state 비용을 반복 측정하고, companion DOM·keyboard·screen reader 수용 기준과 production 인증 경계를 닫는 것입니다. 과거 스파이크 결과는 개인 작업공간의 역사적 참고 자료일 뿐 현재 통과 증거가 아닙니다.
