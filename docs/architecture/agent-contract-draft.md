# Agent 요청·근거·이벤트 계약 초안

> 요약: 최소 Agent 흐름의 요청·근거 bundle·Graph·SSE·취소 의미를 제안합니다. PoC aims.agent.v1과 다른 검토용 계약이며 API 경로·스키마·운영 권한은 아직 확정하지 않습니다.

상태: 2026-10-03 공동 검토용. 아래 필드·코드는 의미를 설명하는 예시이며 실행 schema나 endpoint가 아닙니다.

## 주제 색인

- [적용과 버전](#적용과-버전) · [요청과 실행 접수](#요청과-실행-접수)
- [Knowledge 입력과 출력](#knowledge-입력과-출력) · [답변과 Graph](#답변과-graph)
- [SSE 이벤트](#sse-이벤트) · [취소와 전송 수명](#취소와-전송-수명)

## 적용과 버전

[Agent 설계](agent.md)는 흐름·신뢰 경계·실패 정책과 결정을 소유하고 이 문서는 의미 계약 초안을
소유합니다. 외부 요구사항 정본은 [Notion PRD/SRS](../README.md#요구사항-정본)입니다.
PoC의 `aims.agent.v1`, `POST /v1/agent/runs`, 생성 JSON은 그대로 둡니다.
아래 `aims.agent.draft.v0`는 검토 표식이며 서비스가 지원하는 버전이 아닙니다.
운영 버전·경로·인증 전송·호환 기간은 공동 검토 후 결정합니다. PoC의 title-only citation과
여기의 정확한 구간/버전 인용은 호환되지 않습니다. 승인 후 Pydantic 원본·JSON 생성물·소비자
parser와 drift 검사를 함께 만듭니다.

## 요청과 실행 접수

첫 API 후보는 JSON POST 요청에 SSE를 반환하는 방식입니다. 자동 재연결/재실행은 지원하지 않는
안부터 검증합니다. 인증·CSRF/CORS 방식은 운영 인증 결정에 종속되며 여기서 선택하지 않습니다.

| 요청 필드 | 제안 의미/검증 |
|---|---|
| `protocol_version` | 지원 버전 정확 일치. 알 수 없는 필드·enum 거부 |
| `thread_id` | 실행 그룹 식별자. 서버가 소유/접근 확인, 권한 증명으로 쓰지 않음 |
| `question` | 비어 있지 않은 제한 길이 문자열. 외부 전송 허용을 뜻하지 않음 |
| `graph_context` (optional) | `generation`, `visible_node_ids`, `visible_edge_ids`, `view_revision`. ID/개수 검증; 없어도 P0 질문 가능 |

provider·model·role·원문 텍스트·임의 tool/URL·평가 정답은 요청 필드가 아닙니다.
Graph context는 세대·대상 검증의 힌트이며 권한을 넓히지 않습니다. 첫 흐름에서 기존 Graph
세대와 조회 세대가 다르면 게시 전에 실패시켜 새 snapshot을 요구합니다. 이전 대화 답변을
자동으로 모델 문맥에 넣지 않습니다.
Graph context가 없으면 첫 흐름은 `graph.noop(preserve_view)`와 답변만 제공합니다.
검증되지 않은 클라이언트 snapshot에 자동 focus 명령을 보내지 않습니다.

형식·인증·thread 접근·동시 실행 제한은 SSE 시작 전에 검사합니다. 제안 HTTP 오류는
400/422(입력), 401(인증), 404(없거나 접근 불가), 409(상태/세대 충돌),
429(예산/동시 실행), 503(필수 의존성/정책 판정 불가)입니다. 오류 body는 `code`, 안전한
`message`, 비민감 `correlation_id`로 제한하며 제출 값·내부 예외를 반사하지 않습니다.

접수되면 서버가 추측하기 어려운 `run_id`를 발급하고 주체·thread에 묶습니다.
응답 헤더와 `run.started`의 ID는 일치합니다. 조회/모델 task는 run 등록 후 시작합니다.
ID 수신 전 연결이 끊기면 결과 불명이며 자동 POST 재시도를 하지 않습니다.
초기안은 요청 중복 제거·durable replay를 보장하지 않습니다. 필요하면 별도 멱등 계약을 추가합니다.

## Knowledge 입력과 출력

`KnowledgePort`는 내부 타입 경계이며 아래 필드를 그대로 공개 API에 노출한다는 뜻이 아닙니다.
`AuthContext`는 신뢰된 서버/정책 경계 사이에서만 전달하고 모델에 넣지 않습니다.

| 내부 입력 | 내용 |
|---|---|
| `AuthContext` | 검증된 주체·허용 범위, 정책 revision/유효성 참조. 클라이언트 값 직접 사용 금지 |
| `QueryPlan` | 질문, 허용 project/relation 선택자, evidence 범위. 자유 질의문 없음 |
| `RunBudget` | 전체 deadline, 남은 호출/결과/문맥 예산, 취소 신호. transport timeout도 그 안에 포함 |
| `generation_constraint` | 선택된 세대 또는 현재 게시 세대 요청. 후속 조회도 같은 세대 요구 |

팀원 `find_project`·`traverse_relations`·`get_evidence`를 이 입력에 맞추는 adapter를 검토합니다.
전체 실행에서 하나의 generation을 선택하고 후속 조회는 그 세대를 고정하되 권한 판정은
고정하지 않습니다. MCP 서비스 자격증명이 사용자 권한을 대신하지 않도록 전달·검증해야 합니다.

| `EvidenceBundle` 출력 후보 | 의미/필수 조건 |
|---|---|
| `bundle_id`, `generation` | 실행의 불변 결과 묶음과 검색/Graph 공통 게시 세대. 발급 규칙은 UR-011 |
| 내부 `policy_revision`, `validity` | 현재 권한·삭제/철회·원문 유효성 검증 참조. 외부 공개 여부 별도 결정 |
| `completeness`, `unavailable_components` | `complete/partial`와 빠진 조회 범위. 숨겨진 대상·개수 표현 금지 |
| `evidence[]` | `evidence_id`, `source_id`, `source_version`, 정확한 `locator`, `excerpt`, `generation`, 승인/민감도 판정, retrieval 방법 |
| `nodes[]`, `edges[]` | 안정 ID, 같은 generation, 각 항목의 `evidence_ids`; edge는 관계 유형·양끝·명시/추론 구분·검토 상태 포함 |
| `conflicts[]`, `warnings[]` | 허용 근거 안의 충돌·최신성 불명. 내부 오류·비허용 대상 정보 제외 |

`locator`는 실제 본문 block ID와 인용 구간 등 재해석 가능한 위치입니다. 링크만 있거나 Page ID를
block ID로 복제한 출력은 정확한 구간 근거로 받지 않습니다. 해당 원문 버전 조회가 불가능하면
승인된 snapshot resolver가 필요합니다. 보존·접근 정책은 미정이며 최신 본문으로 조용히 대체하지 않습니다.
title/URL은 권한 검증된 서버 결과로 구성하며 모델이 만든 URL을 사용하지 않습니다.

성공 bundle 또는 `denied_or_unavailable`, `invalid_generation`, `invalid_provenance`,
`timeout`, `dependency_unavailable` 등 정제된 오류의 합 타입을 제안합니다. 검색이 비어 있는
경우와 숨겨진 자료가 있는 경우를 외부에서 구별할 수 없게 합니다. 권한·세대·출처 검증 실패는
빈 성공 bundle로 바꾸지 않습니다.

## 답변과 Graph

모델 후보에는 로컬 evidence 참조와 제한된 답변 부분만 허용합니다. 서버가 인용 metadata와
Graph 명령을 조립합니다. 첫 흐름은 정확한 발췌와 검증된 명시 관계를 사용하고 근거 밖 결론은
거부합니다. 자유 요약·추론은 별도 품질 검증 후 확장합니다.

| 결과 타입 | 필드/규칙 |
|---|---|
| Answer | `answer_id`, `bundle_id`, `generation`, `claims[]`, `citations[]`, `uncertainties[]`. 내부 지식 claim마다 evidence 참조 |
| Citation | `evidence_id`, `source_id`, `source_version`, `locator`, 서버 확인 source link. title만으로 대체 불가 |
| Graph decision | 검증된 `focus_subgraph` 또는 `noop` |
| Abstention | `reason_code`, 안전한 안내, 필요 시 질문 보완. 빈 근거에 생성 답변을 붙이지 않음 |

`focus_subgraph` 후보는 `command_id`, `bundle_id`, `generation`, `base_view_revision`,
허용 `node_ids/edge_ids`, 그 대상의 `evidence_ids`, bounded transition만 가집니다.
수신자는 전체 명령을 먼저 검증해 원자적으로 적용합니다. 임의 HTML/JS·외부 fetch·원문/색인
수정·schema 밖 operation은 없습니다. 수동 상태가 이미 바뀌었으면 자동 focus를 건너뛰고 답변은 유지합니다.
모델은 reset/전체보기를 지시할 수 없습니다.

`noop`은 `reason_code`, `fallback=preserve_view`를 기본으로 제안합니다. 충분한 근거에 Graph
대상이 없는 상태는 실패가 아닙니다. 전체보기/reset은 명시적 사용자 동작이며 OD-005의 화면 배치는 미결정입니다.

## SSE 이벤트

공통 envelope 후보: `protocol_version`, `run_id`, `seq`, `type`, `timestamp`, `payload`.
seq는 run 안에서 1부터 증가하며 SSE id와 같습니다. 근거/Graph/답변을 담는 이벤트의 payload에는
bundle/generation을 요구합니다. 시작 시점에는 아직 세대를 선택하지 않았을 수 있습니다.

| 이벤트 | 핵심 payload/의미 |
|---|---|
| `run.started` | 접수·공개 가능한 예산 요약. 원문/권한 정보 없음 |
| `graph.command` / `graph.noop` | Graph 결정 1회, 답변보다 먼저 전송. 근거 없는 noop은 bundle 참조 없음 |
| `answer.started` | answer/bundle/generation, 검증된 claims·citations·불확실성. claim은 대응 part_index 범위와 evidence_ids를 연결 |
| `answer.delta` | 검증된 답변의 순차 `part_index`, plain text 조각. raw 모델 output 아님 |
| `answer.completed` | 동일 answer/bundle/generation, 전체 part 수. 누락되면 완료로 인정하지 않음 |
| `graph.cancelled` | 자동 Graph 적용을 막는 control 이벤트. run terminal 아님 |
| `result.invalidated` | 해당 run 결과를 UI에서 제거하는 control. 제한 대상 이름/ID 나열 금지 |
| `run.completed` | `outcome=answered/abstained`, 필요 시 보류 이유. terminal |
| `run.cancelled` | 전체 취소가 수락된 run의 terminal |
| `run.error` | 정제된 code·재시도 가능 여부. 기술 실패 terminal |

정상 순서: `run.started → graph.command|graph.noop → answer.started → answer.delta* → answer.completed → run.completed(answered)`.
보류: `run.started → graph.noop → run.completed(abstained)`; 별도 생성 답변은 없습니다.
실패/전체 취소는 시작 후 어느 단계에서나 `run.error/run.cancelled`로 끝나며 순서를 채우려고
Graph 명령을 만들지 않습니다. 첫 terminal 뒤에는 어떤 이벤트도 허용하지 않습니다.

Graph만 취소되면 게시 전에는 command 대신 noop을 보내고 답변을 이어갑니다. 이미 command가
전송된 경우 `graph.cancelled`가 뒤따를 수 있습니다. 권한 철회는 연결이 살아 있으면
`result.invalidated → run.error`로 끝내며 버퍼의 데이터 이벤트를 폐기합니다.
수신자는 데이터 경로와 무효화/취소 control을 모두 처리해야 합니다.

queue에는 아직 seq 없는 후보만 넣습니다. 단일 emitter가 권한 유효성·취소 fence를 확인한 뒤
전송에 넘기는 시점에 seq를 확정합니다. 철회 시 미전송 후보를 폐기하고 다음 연속 seq로
invalidation을 보냅니다. 이미 전송 계층에 넘긴 bytes를 회수하거나 그 seq를 재사용하지 않습니다.
전송 성공/실패를 알 수 없으면 stream을 중단합니다. 이 경계의 철회 경쟁은 운영 정책 API와
합의해야 하며 로컬 lock만으로 분산 권한 철회의 원자성을 보장하지 않습니다.

수신자는 run/version, seq, schema와 참조를 검증합니다. 중복 seq/command_id는 재적용하지 않고
역순·누락 seq는 실패 처리합니다. 새 질문이 이전 실행을 대체하면 명시적으로 취소하고 이전 run의
늦은 이벤트를 무시합니다. timestamp는 정렬 키가 아닙니다. answer.completed만으로 성공을
단정하지 않고 run terminal까지 확인합니다.
seq 누락·schema 실패·terminal 전 disconnect는 해당 run의 표시 중인 답변/인용과 자동 Graph
결과를 제거하고 재시도 상태로 전환합니다. 실패 때문에 invalidation을 놓쳐도 이전 결과를
계속 신뢰하지 않습니다. 독립적인 수동 탐색 상태를 복원할 때도 현재 권한 확인이 필요합니다.

## 취소와 전송 수명

별도 취소 POST 후보 body는 `scope=run/graph`입니다. 경로/오류 형식은 미확정입니다.
인증된 주체와 run 소유를 확인하며 타인/알 수 없는 ID는 같은 404를 반환합니다.
Graph generation이나 원문 ID를 취소 토큰으로 쓰지 않습니다.

응답 후보는 `run_id`, `scope`, `state=cancel_requested/already_terminal`, 안전한 결과 코드입니다.
202 접수는 정리 완료나 원격 provider 중단의 증거가 아닙니다. 중복 취소는 같은 상태를 반환합니다.
로컬 시험에서는 bounded TTL의 terminal tombstone으로 직후 재요청을 구분하고 만료/재시작 후에는
404로 끝냅니다. 운영 보존 기간·다중 worker 처리는 미정입니다.

emitter가 취소 flag·graph fence·seq·terminal 전이를 직렬화합니다. 전체 run 취소 수락 뒤 모델
완료 결과를 게시할 수 없습니다. Graph 취소는 답변 게시를 막지 않습니다.
완료/전체 취소 race는 먼저 확정한 terminal을 유지합니다. Graph만 취소할 때도
command 게시와 같은 경계에서 fence를 확인합니다. UI는 Graph 취소 클릭/수동 탐색 순간 해당
run의 로컬 graph fence를 닫고 animation을 멈춥니다. 클릭부터 ack까지 도착한 명령을 포함해
그 run의 후속 자동 Graph 명령을 모두 무시하되 답변은 계속합니다. 전체 취소 클릭은 답변의
로컬 게시 fence도 즉시 닫습니다. 서버의 취소/오류 control은 계속 처리하며 로컬 중단만으로
원격 작업 종료를 선언하지 않습니다.

SSE는 fetch/ReadableStream 소비를 전제로 검토합니다. heartbeat comment는 seq 없는 전송 유지용이며
run 진행/완료를 뜻하지 않습니다. cache 금지·proxy buffering·idle timeout은 배포 환경에서 검증합니다.
bounded queue·write deadline으로 느린 소비자를 제한하고 disconnect/전송 deadline 초과 시
run task를 취소·정리합니다. replay는 없으며 사용자 재시도는 새 run으로 조회부터 시작합니다.
유효한 terminal 수신 뒤의 정상 연결 종료는 전송 실패로 보지 않습니다.

완료 후 오래 표시되는 답변·Graph도 권한 철회/원문 무효화 대상입니다. 종료된 SSE 결과의
재접근 검사와 UI 무효화 전달/만료 정책은 권한·API·Graph 계약의 공동 검토 사항입니다.
이는 UR-004의 인증/취소, UR-010의 API 계약, UR-011의 Graph schema에 걸친 추가 설계 질문이며,
각 UR이 이 운영 정책을 이미 정의했다는 뜻은 아닙니다.
첫 fake 시험만으로 운영 철회 보장을 주장하지 않습니다.
