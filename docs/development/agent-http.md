# Agent HTTP·SSE 실행 안내

> 요약: 합성 Agent를 HTTP/SSE로 실행하고 소유자 취소·연결 종료를 처리한다. 시험용 경로와 제한을 구현했으며 기존 CLI는 유지한다. 실제 인증·파이프라인·운영 배포는 후속 범위다.

상태: 2026-10-15 로컬 구현·검증. 아래는 실행 코드의 시험용 명세이며 공동 운영 계약의 승인본이 아니다.
입력과 SSE의 필드는 [models.py](../../services/agent/src/aims_agent/models.py), HTTP 경로는
[app.py](../../services/agent/src/aims_agent/app.py)를 정본으로 확인한다.

## 주제 색인

- [실행](#실행) · [요청과 응답](#요청과-응답) · [신원 확인과 소유권](#신원-확인과-소유권)
- [공유 합성 그래프와 질문 맥락](#공유-합성-그래프와-질문-맥락)
- [수정할 코드](#수정할-코드) · [취소와 전송 수명](#취소와-전송-수명) · [검증과 한계](#검증과-한계)

## 실행

Python 3.11 이상, PowerShell 7에서 `services/agent`로 이동한 상태다.
기존 [CLI 설치·실행](../../services/agent/README.md#실행과-검증)에 HTTP extra만 추가한다.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[http]"
.\.venv\Scripts\python.exe -m aims_agent.server --port 8001
```

이 명령은 `create_demo_app`을 단일 Uvicorn 서버로 실행하는 **합성 로컬 데모**다.
`127.0.0.1`에 바인딩하고 loopback 접속·허용 Host·동일 Origin을 확인하며
`synthetic-user`와 `synthetic-thread`를 사용한다. 사용자 인증으로 취급하지 않는다.
브라우저의 다른 origin 접근을 열지 않으며 실제 문서·LLM·기존 PoC의 환경 설정을 읽지 않는다.
일반 `create_app()`은 신원 확인 함수가 없으면 실행과 취소를 모두 401로 거절한다.

의존성을 직접 조립할 때는 `AgentServer(create_app(...)).run()`을 사용한다.
[AgentServer](../../services/agent/src/aims_agent/server.py)는 연결 종료를 기다리기 전에 실행을 취소한다.
일반 `uvicorn aims_agent.app:create_demo_app --factory` 명령은 활성 요청이 끝난 뒤에야 lifespan을 종료하므로
이 조기 취소 경로를 사용하지 않는다.

다른 PowerShell에서 다음 요청을 보낸다. 실제 키는 필요 없다.

```powershell
$body = '{"protocol_version":"aims.agent.synthetic.v0","thread_id":"synthetic-thread","question":"합성 테스트 프로젝트는 무엇을 검증하나요?"}'
curl.exe -N -X POST http://127.0.0.1:8001/experimental/agent/runs -H 'Content-Type: application/json' --data-raw $body
```

CLI는 기존처럼 `python -m aims_agent`로 실행한다. HTTP 패키지·포트·인증 설정을 기본 CLI에 추가하지 않았다.

제품 화면을 함께 제공하는 `--web services/web/out` 옵션과 빌드 절차는
[제품 웹 실행](../../services/web/README.md#실행)을 따른다. 같은 주소의 정적 파일만 추가하며 API의 Origin·Host·신원 검사는 유지한다.

## 요청과 응답

| 요청 | 정상 응답 | 의미 |
|---|---|---|
| `GET /healthz` | 200 JSON | lifespan 시작 후 새 실행을 접수할 수 있는지 확인. 인증 시스템의 준비 상태를 보증하지 않음 |
| `GET /experimental/graph?thread_id=synthetic-thread` | 200 JSON | 같은 신원·thread 검사 후 공유 합성 그래프와 인용 대상 반환. `Cache-Control: no-store` |
| `POST /experimental/agent/runs` | 200 `text/event-stream; charset=utf-8` | 입력·신원·thread 접근·실행 수를 확인한 뒤 등록하고 SSE 전송 |
| `POST /experimental/agent/runs/{run_id}/cancel` | 202 또는 200 JSON | 본인 실행에 전체 취소 요청. 이미 terminal이면 200 |

실행 요청은 `RunRequest`의 `thread_id`, `question`, 선택적 `protocol_version`, `graph_context`를 사용한다.
버전을 생략하면 `aims.agent.synthetic.v0`가 적용된다. 다른 버전·추가 필드·사용자 run ID·role·model은 거절한다.
질문은 공백 정리 후 1~1000자다. `Content-Type: application/json`을 사용하며 본문은 최대 8192 bytes다.

취소 요청은 빈 본문 또는 `{"scope":"run"}`이다. JSON 본문이 있으면 JSON Content-Type이 필요하다.
Graph 전용 취소나 추가 필드는 지원하지 않는다. 응답 예시는 다음과 같다.

```json
{"run_id":"run-서버에서받은ID","scope":"run","state":"cancel_requested"}
```

중복 취소도 실행 중에는 202 `cancel_requested`, 종료 기록이 남아 있으면 200 `already_terminal`이다.
타인·없음·권한 없는 run은 같은 404 `run_unavailable`로 처리한다.

SSE는 CLI와 같은 `Event.to_sse()` 형식이다. `id`와 `seq`는 1부터 연속이며,
`X-AIMS-Run-ID` 헤더와 모든 이벤트의 `run_id`가 같다. 근거 1개의 정상 실행은 6개, 근거 없음은 3개 이벤트다.
`Cache-Control: no-store, no-transform`, `X-Accel-Buffering: no`를 보낸다.
재연결·재실행·replay는 없으며 `Last-Event-ID` 요청은 409로 거절한다.

이 API의 입력·신원·접수 오류는 SSE 시작 전에 `{"code":"안전한오류코드"}` JSON으로 응답하며 입력 값·신원·내부 예외를 반사하지 않는다.

| HTTP 상태 | 상황 |
|---|---|
| 401 | 신원 확인 미설정·미인증·비활성 신원 |
| 404 | thread 또는 run이 없거나 접근 불가 |
| 408 / 413 / 415 / 422 | 본문 수신 시간 초과 / 본문 초과 / Content-Type 오류 / 입력 형식·버전 오류 |
| 409 / 429 | replay 요청·서버 ID 충돌 / 활성 실행 상한 |
| 503 | 신원 판정 장애·시간 초과, lifespan 미시작 또는 종료 중 |

헤더 전송 후 조회·모델 실패는 HTTP 200 안의 정제된 `run.error`로 끝난다.
클라이언트는 HTTP 200이나 `answer.completed`만으로 성공을 판단하지 않고 terminal까지 확인한다.

## 공유 합성 그래프와 질문 맥락

그래프 정본은 [synthetic.json](../../services/agent/src/aims_agent/fixtures/synthetic.json)이며,
응답 schema는 [graph.py](../../services/agent/src/aims_agent/graph.py)의 `aims.graph.synthetic.v0`다.
서버가 원문의 버전·구간·발췌를 검증한 뒤 nodes, edges, citation→targets, 예시 질문을 반환한다.
정확히 일치하는 출처 식별자를 사용하며 그래프 이름으로 인용을 추측하지 않는다.
노드 ID 중복·없는 endpoint·없는 target·중복 evidence binding은 거절한다.

실행 JSON에는 다음 선택적 필드를 추가할 수 있다. 기존 맥락 없는 실행과 SSE envelope·citation 필드는 유지한다.

```json
{
  "protocol_version": "aims.agent.synthetic.v0",
  "thread_id": "synthetic-thread",
  "question": "선택한 항목의 근거를 알려줘.",
  "graph_context": {
    "dataset_id": "synthetic-ams",
    "generation": "synthetic-generation-1",
    "kind": "node",
    "id": "technology-thanos"
  }
}
```

`kind`는 `node` 또는 `edge`다. 제목·요약·본문·권한 등 추가 필드는 422로 거절한다.
합성 adapter는 dataset·generation·선택 ID를 검증하고 선택 대상의 근거만 반환한다.
runner도 GraphPort를 별도로 조회해 선택별 citation binding 전체와 반환 근거를 대조한다.
선택한 세대/반환 묶음의 세대 불일치는 `invalid_generation`, 없는 대상·dataset/출처 tuple 불일치는
`invalid_provenance`로 끝나며 답변을 게시하지 않는다. 선택 맥락이 있는 직접 `run_agent` 호출에는 `graph` 인자도 필요하다.
현재는 등록된 예시/맥락 질문만 지원하고, 선택 항목과 무관한 질문이나 모르는 질문은 보류한다.

`create_app`의 기본 합성 adapter 하나가 조회와 graph 양쪽을 제공한다.
별도 adapter 주입 시 `create_app(knowledge=adapter, graph=adapter, authenticate=...)`처럼 같은 자료와 권한을 제공해야 한다.
`graph`가 없는 custom adapter는 그래프 GET에 503을 반환하며 임의의 합성 fallback을 만들지 않는다.
GET 조회는 `ProviderTasks`의 동시 작업 상한을 Agent와 공유하고 HTTP 조회 제한 시간 안에서 기다린다.
disconnect·호출자 취소·서버 종료·timeout 때 결과 게시를 차단하고 공급자에 취소를 요청한다.
취소를 늦게 처리하면 기본 0.1초 정리 유예 뒤에도 task를 소유하며, 뒤늦은 성공·예외는 회수만 한다.
반환 직전 thread 접근·policy revision·서버 접수 상태를 재검사한다. 서버와 브라우저 모두 128 KiB를 제한하며 브라우저 수신 시간은 5초다.
선택 맥락 질문은 graph 읽기 1회와 기존 Knowledge 최대 5회(`retrieve + resolve`)가 같은 `RunBudget` deadline을 쓴다.
현재 제한은 합성 시험 값이며 운영 하위 그래프 조회 계약이 아니다.

서버의 `graph.noop(preserve_view)`는 기존처럼 자동 그래프 변경을 보내지 않는다.
웹의 명시적인 인용 클릭·일치 조건·탐색 복구·권한 오류 처리 정본은 [웹 상태 경계](../../services/web/README.md#그래프와-agent의-경계)다.
외부 LLM 허용 목록은 기존 합성 검증 질문/본문에 한정되며 AMS 그래프 질문까지 확대하지 않았다.

## 신원 확인과 소유권

서버 조립 시 `create_app(authenticate=..., knowledge=..., gateway=...)`로 의존성을 전달한다.
`authenticate`는 `async (Request) -> AuthContext | None` 함수다. 서버가 검증한 주체와 thread 접근 범위를 돌려준다.
신원 판정 장애는 503이며 사용자 JSON·임의 헤더를 기본 신원으로 신뢰하지 않는다.
시험의 `x-test-user`는 테스트가 주입한 함수에만 있고 실행 코드에는 없다.

각 요청에서 신원을 확인하고 실행을 주체·thread에 묶는다. 실행 중 검사는 기존 runner의 `active`·`policy_revision`을 사용한다.
실제 인증·문서 ACL·분산 철회 전달을 구현한 단계는 아니다. 인증 callback 하나로 운영 철회까지 해결됐다고 보지 않는다.
주입된 Knowledge/gateway 클라이언트는 호출자가 생성·종료한다. 앱은 `ProviderTasks`와 `RunRegistry`를 lifespan 동안 공유한다.
HTTP 설정만으로 모델을 호출하지 않으며 선택적 gateway 주입은 [LLM 연결 범위](../../services/agent/README.md#선택적-llm-연결)를 따른다.

## 수정할 코드

| 파일 | 책임 | 관련 검사 |
|---|---|---|
| [app.py](../../services/agent/src/aims_agent/app.py) | 요청 크기·시간 제한, 신원·thread 확인, 접수·취소 경로, lifespan 조립 | [test_http.py](../../services/agent/tests/test_http.py) |
| [server.py](../../services/agent/src/aims_agent/server.py) | Uvicorn 연결 대기 전 접수 차단·실행 취소, 합성 서버 실행 | [test_server.py](../../services/agent/tests/test_server.py) |
| [run_registry.py](../../services/agent/src/aims_agent/run_registry.py) | 실행 ID·소유자·취소 신호·수용 수·짧은 종료 기록 | [test_run_registry.py](../../services/agent/tests/test_run_registry.py) |
| [http_stream.py](../../services/agent/src/aims_agent/http_stream.py) | 기존 SSE bytes 전송, write timeout·disconnect, iterator 정리 | [test_http_lifecycle.py](../../services/agent/tests/test_http_lifecycle.py) |
| [runner.py](../../services/agent/src/aims_agent/runner.py) | 조회·모델·답변·단일 terminal과 실행 예산 | [Agent 검사](../../services/agent/tests/test_agent.py)·[모델 실행 검사](../../services/agent/tests/test_model_run.py) |

실행 순서는 `입력·신원 확인 → registry 등록 → HTTP 헤더 → run_agent 순회 → 전송·정리`다.
HTTP 모듈이 조회·모델 판단을 복제하지 않는다. core는 FastAPI Request나 Response를 받지 않는다.

## 취소와 전송 수명

현재 기본 제한은 `HttpLimits`와 `RunRegistry`에서 확인한다. 운영 SLO 값이 아닌 단일 프로세스 시험 값이다.

- 활성 run 최대 16개. 취소 접수만으로 자리를 반환하지 않고 전송 정리 후 반환한다.
- 종료 기록 최대 128개·60초. 질문·답변 없이 주체·thread·종료 시각만 보관한다. 만료·재시작 후 취소 재요청은 404다.
- 신원 판정과 본문 수신은 각각 최대 5초, 매 header/body write는 최대 2초다. 조회·모델의 전체 실행 deadline은 별도 `RunBudget`이다.
- `AgentServer`는 종료 요청을 처리할 때 새 run 접수를 막고 취소 신호를 보낸다. 기본 1초 대기 후 남은 HTTP task를 취소하고 다시 최대 1초 기다린다. 이후 Uvicorn이 연결을 정리하고 lifespan에서 공급자 정리를 수행한다.

실행 취소는 runner가 `run.cancelled`로 끝낸다. 이미 게시한 결과가 있으면 먼저 `result.invalidated`를 보낸다.
terminal을 전송 계층에 넘긴 뒤 취소가 오면 그 terminal을 유지하고 `already_terminal`로 응답한다.
이미 send에 넘긴 bytes는 회수할 수 없다. UI는 사용자가 취소한 run의 후속 데이터 표시를 즉시 막고 control은 계속 처리해야 한다.

disconnect는 ASGI 2.0·2.4 모두 다음 write를 기다리지 않고 감지한다. write timeout·전송 오류에서는
수신 여부가 불명확하므로 추가 terminal을 만들지 않고 연결을 끝낸다. terminal 없이 끊긴 결과는 클라이언트가 폐기해야 한다.
전송은 한 프레임씩 당겨 쓰며 별도 무제한 queue가 없다. ASGI/OS/proxy 버퍼의 회수나 원격 모델·과금 중단을 보장하지 않는다.

취소를 무시한 공급자는 논리적 run 종료 뒤에도 `ProviderTasks`가 추적한다.
정리 유예·상한·물리적 종료의 차이는 [공급자 작업 정리](../../services/agent/README.md#취소와-작업-정리)를 따른다.
registry는 단일 이벤트 루프·프로세스 메모리다. 여러 worker 취소, 재시작 복원, heartbeat·proxy·운영 인증은 후속 범위다.

## 검증과 한계

2026-10-15 Python 3.14.7·FastAPI 0.141.1·Starlette 1.6.0 환경에서 확인했다.

- Agent 전체 217개 통과. 기존 CLI, 입력·접근 거부, 취소·모델/조회 오류·권한 변경, 두 실행의 격리와 종료 기록의 만료·상한을 검사했다.
- ASGI send/receive를 직접 제어해 헤더·첫 프레임 도착 후 취소, 느린 write·disconnect·AnyIO 반복 취소·서버 종료·늦은 공급자 결과를 확인했다.
- 공급자가 권한 철회와 동시에 실패하는 경우 현재 접근 상태가 오류 판정보다 우선하도록 보완하고 직접 회귀 검사도 추가했다.
- 실제 Uvicorn을 임시 `127.0.0.1` 포트에서 실행해 health 200, 정상 6개 SSE, 취소 202와 `run.cancelled`, 정상 종료 후 활성 run·미완료 공급자 0개를 확인했다. 서버는 종료했다.
- lint·의존성 일치와 문서 검사를 수행했다. 검증은 일반 Windows 환경에서 외부 모델 호출 없이 합성 자료로 실행했다.

2026-10-15 PR #5 종료 처리 수정의 로컬 재검증:

- 기본 Uvicorn의 lifespan 종료만 사용하면 활성 요청이 먼저 끝나기를 기다리는 문제를 확인했다. `AgentServer`는 그 대기 전에 run 접수를 닫고 취소한다.
- 실제 loopback 회귀 4개를 포함해 Agent 전체 221개가 통과했다. 조회·모델 대기 중 서버 종료가 `run.cancelled`로 끝나며, 늦은 공급자는 서버 종료 뒤에도 소유자가 추적하고 gate를 열면 회수되는지 확인했다.
- 프로세스 안에서 조기 취소를 제거하면 실제 Uvicorn 회귀가 종료 지연을 검출했다. 테스트의 외부 HTTP 차단은 유지했다.
- Python lint·의존성 일치·문서 링크 검사와 서버 진입점 도움말 실행을 확인했다. 원격 CI·리뷰 상태는 PR의 해당 head에서 별도로 확인한다.

새 빈 가상환경 설치, 실제 파이프라인·조직 인증·proxy·UI·부하·배포·원격 CI를 검증한 기록은 아니다.

2026-10-15 후속 검증: Agent 전체 **260개 통과**. 선택을 무시한 검색 결과·출처 tuple 변경을 게시 전에 거절했고,
graph GET의 timeout·disconnect·호출자 취소·동시 상한·과대 응답·서버 종료를 검사했다.
실제 loopback Uvicorn에서도 종료 전에 graph 요청을 끝내고, 취소를 늦게 처리하는 공급자의 결과는 게시하지 않음을 확인했다.
Python lint·의존성·생성 예제 일치를 확인했다. 브라우저 11개 시나리오의 범위는 [웹 검증](../../services/web/README.md#검증)을 따른다.
이 검증에는 실제 파이프라인·외부 LLM·운영 인증·외부 배포가 포함되지 않는다.
