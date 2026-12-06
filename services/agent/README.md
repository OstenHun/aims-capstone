# 합성 근거 기반 최소 Agent

> 요약: 합성 근거 조회·원문 검증·발췌 답변을 CLI와 HTTP/SSE로 실행한다. 선택적 LLM은 근거를 선택하며 HTTP는 신원 확인 주입·전체 취소를 지원한다. 운영 인증·실제 파이프라인은 후속 범위다.

상태: 2026-10-15 로컬 개발 단위. 운영 API나 공동 계약의 승인·확정을 의미하지 않는다.

## 학회원용 Notion 검색

제품 서버의 `--qdrant` 모드는 배포 시 설정한 Qdrant 컬렉션과 임베딩(텍스트 벡터 변환) 서비스를 사용합니다. 기본 화면은 조직 → 활동 공간 → 프로젝트 → 문서 지도입니다. 질문하면 부원의 열람 범위에서 현재 공개된 문서 구간을 조회하고 같은 버전의 구간을 다시 확인한 뒤 발췌를 제공합니다. `AIMS_MEMBER_ANSWER_POLICY`에 부원 답변 승인 파일(`purpose: member-document-answers-v1`)을 주면 후보 8개에서 제목만 있는 구간과 중복을 빼고 근거 최대 4개를 골라 LiteLLM이 답 문장을 씁니다. "~가 있었어?", "뭐가 있어?"처럼 여러 기록을 모아 달라는 질문은 LiteLLM이 검색어를 1~3개 더 만들고(질문만 보냄, 실패하면 원래 질문만), 검색어마다 가장 가까운 문서를 번갈아 골라 문서당 구간 하나씩 근거 최대 10개를 읽은 뒤 문서별로 한 줄씩 최대 8줄로 답합니다. 키워드 보조 컬렉션(`QDRANT_KEYWORD_COLLECTION`)을 설정하면 뜻 검색과 키워드 검색 순위를 RRF로 합칩니다([배포 안내](../../deploy/qdrant/README.md#키워드-보조-컬렉션)). 서버는 문장마다 붙은 근거 번호와 원문 구절이 실제 발췌에 있는지 검사하고, 모델에 보내기 전과 게시 직전에 근거를 다시 확인해 하나라도 바뀌면 답을 버립니다. 근거가 질문에 답하지 못하면 찾지 못했다고 끝냅니다. 모델 주소·모델·키·CA는 일반 대화와 같은 `AIMS_GENERATION_*`, `AOLDA_AIMS_API_KEY`를 쓰되 승인 파일은 따로 둡니다. 부원 답변의 출력 토큰(`AIMS_GENERATION_MAX_OUTPUT_TOKENS`)은 기본·최대 4000입니다. 모델의 추론 토큰도 여기에 들어가, 1,500에서는 목록 답이 가끔 잘렸습니다. `AIMS_MEMBER_REASONING_EFFORT`(`low`·`medium`·`high`, 기본 끔)를 주면 목록 질문의 검색어 만들기와 목록 답에만 그 값을 `reasoning_effort`로 보냅니다. 목록 답이 30초 실행 시간에 걸리지 않게 하려는 것이며, 받지 않는 모델에는 설정하지 않습니다. 지도와 일치하는 인용을 선택하면 해당 문서로 이동합니다. 짧은 후속 질문은 마지막으로 확정된 문서 범위에서 조회합니다. 새 대화와 새로고침은 빈 탐색 경로로 시작합니다.

```sh
python -m aims_agent.server --qdrant --host 0.0.0.0 --port 8001 --web services/web/out
```

- 학회원 인증 게이트웨이에서 로그인과 회원 자격을 확인한 후 요청의 `X-Aims-Member-Id`와 `X-Aims-Gateway-Key`를 **덮어써서** 서버로 전달합니다. 회원별 고정 식별자는 영문·숫자와 `_@.:-`를 허용합니다. 서버의 `AIMS_MEMBER_GATEWAY_KEY`는 게이트웨이와 공유하는 32자 이상의 무작위 ASCII 비밀값입니다. 브라우저에는 전달하지 않습니다.
- `AIMS_PUBLIC_ORIGIN`에 브라우저가 사용하는 HTTPS 출처(예: `https://aims.example.org`)를 지정합니다. 서버와 게이트웨이 사이도 신뢰하는 내부 통신 경로를 사용합니다. Qdrant 자격에는 조회 권한을 부여합니다.
- 대화 식별자, 최근 질문 맥락, 취소 가능한 실행은 해당 회원과 서버 프로세스에 묶입니다. 1차 배포는 단일 서버 인스턴스를 사용합니다. 서버 재시작 또는 30분 비활동 만료 뒤에는 화면에서 새 대화를 시작합니다.
- `GET /healthz` 응답의 `retrieval_backend: qdrant`는 제품 모드 표식입니다. 기동 시 저장소 규격을 검사하며, 실행 중 검색 장애는 질문 요청에서 별도 오류로 전달합니다. 이 모드는 검증된 원문 발췌를 사용하며 언어 모델을 호출하지 않습니다.

## 시연 모드

`--demo`는 실제 Notion·Qdrant·로그인 없이 가짜 동아리 기록으로 학회원 화면 전체를 띄웁니다. 지도에서 프로젝트를 열고 6개 항목과 근거 문서를 본 뒤, 질문해 인용 답변을 받는 흐름을 그대로 체험할 수 있습니다. 동아리 밖 사람에게 보여 줄 때 씁니다.

```sh
cd services/web && npm ci && npm run build && cd ../agent
python -m pip install -e ".[http,llm]"
python -m aims_agent.server --demo --port 8001 --web ../web/out
```

- 기록은 `fixtures/demo`의 [문서 23건](src/aims_agent/fixtures/demo/documents.json), [조직도](src/aims_agent/fixtures/demo/organization.json), [6개 항목 대본](src/aims_agent/fixtures/demo/facets.json)이 전부이며 인물·수치·회의 내용은 모두 지어낸 것입니다. 화면 머리에 "시연용 가짜 기록"이 표시되고 인용에는 Notion 원문 링크 대신 그 안내가 나옵니다.
- 6개 항목은 모델 대신 대본이 쓰지만 제품과 같은 생성기와 인용 검사를 거칩니다. 대본 문장의 인용 구절이 문서에 없으면 그 문장은 지도에 오르지 않습니다.
- 검색은 임베딩 없이 키워드 조각을 드문 정도로 가중해 고릅니다. 기록과 상관없는 질문에는 찾지 못했다고 답하고, 지도에서 고른 문서에 대한 질문은 그 문서의 구간을 읽습니다. 누구나 질문할 수 있으므로 모델 설정(`AIMS_MEMBER_ANSWER_POLICY` 등)이 있어도 LiteLLM을 부르지 않고 발췌를 그대로 답합니다.
- 로그인이 없습니다. 서버가 브라우저마다 익명 방문자 쿠키(`HttpOnly`, `SameSite=Lax`)를 주고, 방문자마다 대화를 따로 갖습니다(1인 16개, 서버 전체 128개). 다른 사이트 페이지가 보내는 요청에는 이 쿠키가 실리지 않아 남의 대화에 닿지 못하며(다른 aolda.net 호스트는 같은 사이트로 봅니다), `Sec-Fetch-Site: cross-site` 요청은 거절합니다. `--qdrant`와 함께 쓸 수 없으며 `GET /healthz`는 `retrieval_backend: demo`를 알립니다.

## 주제 색인

- [실행과 검증](#실행과-검증) · [서버 실행 ID](#서버-실행-id) · [합성 데이터의 실제 값](#합성-데이터의-실제-값)
- [HTTP/SSE 실행·시험용 명세](../../docs/development/agent-http.md)
- [선택적 LLM 연결](#선택적-llm-연결) · [팀원 읽기 도구와 연결](#팀원-읽기-도구와-연결)
- [구현 흐름과 책임](#구현-흐름과-책임) · [현재 제한과 다음 단계](#현재-제한과-다음-단계)
- [코드 읽는 순서](#코드-읽는-순서) · [수정할 파일 찾기](#수정할-파일-찾기) · [취소와 작업 정리](#취소와-작업-정리)
- [제품 코드의 확장 구조와 후속 개발 순서](../../docs/development/product-agent.md)
- [로컬 검증 기록](#로컬-검증-기록)
- [최소 흐름과 모듈 책임](../../docs/architecture/agent.md#최소-수직-흐름)
- [팀원 파이프라인과 연결](../../docs/architecture/agent.md#파이프라인과-연결)
- [요청·근거·SSE·취소 계약 초안](../../docs/architecture/agent-contract-draft.md)
- [첫 검증 시나리오](../../docs/architecture/agent.md#첫-검증-시나리오) · [공동 결정과 착수 조건](../../docs/architecture/agent.md#공동-결정과-착수-조건)
- [담당과 책임](../../docs/architecture/README.md#담당과-의존-관계)

## 실행과 검증

PowerShell 7에서 이 폴더로 이동한다. Python 3.11 이상이며 새 설치 환경에서 실행할 수 있다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m aims_agent
.\.venv\Scripts\python.exe -m aims_agent "없는 프로젝트에 대해 알려줘"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check src tests
```

CLI는 SSE 프레임을 stdout에 출력한다. HTTP 포트를 열지 않는다. 정상 질문은 원문 발췌와 인용 metadata를,
알 수 없는 질문은 `abstained/no_evidence`를 반환한다. 기본 실행은 LLM·Notion·Fuseki·실제 자료 설정을 읽거나 호출하지 않는다.

서버 실행 함수는 [run_agent](src/aims_agent/runner.py)이며, 호출자가 검증한 요청·서버 신원·조회 공급자와
공유 작업 소유자 `ProviderTasks`를 전달한다. 작업 소유자의 수명은 [취소와 작업 정리](#취소와-작업-정리)를 따른다.
`AuthContext`는 서버 내부 컨텍스트이며 CLI·시험에서는 가짜 주체로 구성한다. 컨텍스트 생성 자체는 인증이 아니다.
JSON 요청에서 role·identity·model·원문을 받지 않는다.
실제 HTTP adapter는 SSE를 시작하기 전에 인증과 thread 접근을 확인해야 한다.

HTTP 실행은 [Agent HTTP·SSE 안내](../../docs/development/agent-http.md)의 HTTP extra 설치와
`aims_agent.app:create_demo_app` factory를 사용한다. loopback 합성 데모를 명시적으로 선택하며,
일반 `create_app()`은 신원 확인 함수가 없으면 실행·취소를 거절한다.
실행 접수·취소 경로와 오류 상태는 같은 안내에서 관리한다.

### 선택적 LLM 연결

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[llm]"
# 실행 환경에는 승인된 게이트웨이용 AOLDA_AIMS_API_KEY가 설정돼 있어야 한다.
$env:AIMS_LLM_BASE_URL = "https://llm.aolda.net/v1"
$env:AIMS_LLM_MODEL = "aolda/aolda-routing-v1"
.\.venv\Scripts\python.exe -m aims_agent --llm
```

`--llm`을 명시했을 때만 [AoldaGateway](src/aims_agent/aolda_gateway.py)를 만든다.
기존 PoC의 `AIMS_LLM_ENABLED` 값만으로 기본 CLI가 모델을 호출하지 않는다.
`.env` 파일을 자동으로 탐색하거나 다른 작업 사본의 키를 읽지 않는다. 키를 명령 인자나 Git에 넣지 않는다.
키가 없거나 설정이 잘못되면 SSE 시작 전 CLI 오류로 끝난다. 기본 CLI에는 LLM extra가 필요 없다.

`AIMS_LLM_BASE_URL`, `AIMS_LLM_MODEL`, `AOLDA_AIMS_API_KEY`는 필수다.
이전에 키만 설정해서 실행했다면 위 예시처럼 주소와 모델도 추가한다.
주소·모델은 [승인된 조합](src/aims_agent/policy/aolda-responses.json)과 일치해야 한다.
새 연결 대상은 서비스 담당자가 승인한 뒤 이 설정 파일에 반영한다.
모델 호출에는 `store=false`를 사용하고 redirect, client retry, 환경의 proxy 자동 사용을 끈다.
선택 설정은 `AIMS_LLM_TIMEOUT_SECONDS`(기본 30초, 최대 30초)와
`AIMS_LLM_MAX_OUTPUT_TOKENS`(기본 512, 최대 2000)다.

전송 데이터는 **이 패키지의 체크인된 질문 두 개와 근거 ID·발췌**로 제한한다.
합성 표식뿐 아니라 fixture의 질문·발췌가 정확히 일치하는지 검사하므로 임의 질문·변경된 본문은 전송하지 않는다.
신원·thread·원문 전체·로컬 자료·평가 기대값은 입력에 포함하지 않는다.
응답 본문은 64KiB, 모델 선택 텍스트는 2000자로 제한한다.

실행 순서는 `retrieve → resolve → 근거 검증 → 모델 선택 1회 → 선택 검증 → SSE`다.
모델은 `{"evidence_ids":["synthetic-evidence-goal"]}` 형태의 후보만 반환한다.
[answers.py](src/aims_agent/answers.py)가 schema·중복·조회된 ID 집합을 검사하고,
서버가 선택된 근거의 **정확한 원문 발췌와 인용**을 만든다. 자유 요약·모델의 도구 자율선택은 구현하지 않았다.

빈/부분/충돌 근거와 출처 오류에는 모델 호출이 0회다. 미완료 응답·도구 호출·없는 ID·자유 문장을
포함한 후보는 게시 전에 거절한다. 모델 실패 때 숨은 재시도나 오프라인 답변 대체를 하지 않는다.
오류 코드 `invalid_model_output`은 이 내부 실험 wire에 추가했으며 공동 운영 계약 변경은 아니다.

조회 호출은 기존 `RunBudget.max_calls`(최대 5회), 모델 호출은 고정 1회다.
모델과 조회는 **하나의 실행 deadline**과 `ProviderTasks` 용량을 공유한다.
기본 CLI의 deadline은 기존 2초, `--llm` CLI의 전체 deadline은 30초다.
코드에서 `gateway=`를 주입할 때는 호출자가 `RunBudget`과 gateway의 수명·종료를 관리한다.

### 로컬 일반 대화

개인 대화 서버에 `--general-chat-policy <승인 파일>`과 `--conversation-db`를 지정하면, 일반 질문과 같은 사용자의 같은 대화에 저장된 최근 일반 문답을 Chat Completions API로 보낸다. 화면에는 일반 답변으로 표시하고 근거 인용을 붙이지 않는다. 서버의 현재 모드와 화면이 확인한 모드가 다르면 접수 전에 거절하고 초안을 보존한다.

백엔드 환경에 `AIMS_GENERATION_BASE_URL`, `AIMS_GENERATION_MODEL`, `AOLDA_AIMS_API_KEY`를 설정한다. API 키는 브라우저나 승인 파일에 넣지 않는다. 승인 파일은 서비스 담당자가 배포하고, 서버 시작 시 환경의 HTTPS `/v1` 주소와 모델을 파일의 값과 대조한다. 사설 CA를 쓰는 주소에는 `AIMS_GENERATION_CA_FILE`로 서버에 마운트한 CA 번들을 지정한다. 인증서와 호스트 이름 검증은 계속 적용된다. 아래는 파일 형식의 예시다.

```json
{
  "purpose": "private-general-chat-v1",
  "base_url": "https://approved-inference.example/v1",
  "model": "approved-model-alias"
}
```

승인 파일과 기존 `AIMS_CONVERSATION_KEY`를 준비한 뒤 저장소 루트에서 실행한다. `$chatDb`에는 대화 DB 경로, `$approvedChatPolicy`에는 승인 파일 경로를 지정한다. 개인 대화는 기존 로컬 인증을 사용한다.

```powershell
./services/agent/.venv/Scripts/python.exe -m aims_agent.server --web services/web/out --conversation-db $chatDb --general-chat-policy $approvedChatPolicy
```

### 팀원 읽기 도구와 연결

2026-10-15 GitHub·Notion 확인 결과 현재 공유된 제품 파이프라인 구현은 없는 것으로 두고 개발한다.
이번 실행과 테스트의 읽기 공급자는 `FakeKnowledge`다. 과거 조회 PoC를 현재 제품의 연결 대상으로 정하지 않는다.

[KnowledgePort](src/aims_agent/knowledge.py)의 `retrieve`(근거 묶음)와 `resolve`(정확한 버전·구간의 원문)가
현재 연결 지점이다. 공급자가 준비되면 우리 내부 타입과 상대 반환형을 함께 검토해 adapter를 붙인다.
Python 함수·HTTP·MCP 중 전달 방식은 연결 상대에 맞추며 별도 서버가 반드시 필요한 것은 아니다.
현재 schema의 합성 전용 제약과 gateway의 실제 자료 전송 제한도 그때 함께 검토한다.

### 서버 실행 ID

서버에서 준비한 ID는 `run_agent(..., provider_tasks=provider_tasks, run_id="server-run-42")`로
전달한다. 모든 이벤트의 `run_id`가 이 값을 사용한다. 생략하거나 `None`을 주면 기존처럼
`run-`과 UUID hex로 새 ID를 생성하므로 CLI의 호출 방식과 출력 형식은 같다.

ID는 [Identifier](src/aims_agent/models.py)의 기존 규칙을 따른다. 영문·숫자·`_ . : -`로 이루어진
1~100자 문자열이며 형식이 틀리거나 문자열이 아니면 `ValidationError`를 호출자에게 전달한다.
이때 이벤트 게시와 공급자 호출은 모두 0회다. 잘못된 서버 인자를 원문 검증 오류로 바꾸지 않는다.

검증은 async iterator의 **첫 순회 시점**에 실행된다. `run_agent(...)` 호출만으로 검증이 끝난 것은
아니므로 향후 HTTP adapter는 응답 헤더 전 ID·신원을 확인해야 한다. ID의 유일성과 실행 소유권은
호출 서버가 관리할 책임이며 이 인자는 인증 수단이 아니다. 사용자 JSON의 `run_id`는 계속 거절한다.

## 합성 데이터의 실제 값

[synthetic.json](src/aims_agent/fixtures/synthetic.json)에 새 값이 있다. **모든 프로젝트·문서·ID·권한은 가상**이며
실제 팀 자료나 수집기의 반환 값을 복제하지 않았다. 기존 Thanos PoC fixture와 별개다.

| 항목 | 입력 값 |
|---|---|
| 질문 | `합성 테스트 프로젝트는 무엇을 검증하나요?` / `합성 테스트 프로젝트의 검증 목표는?` |
| 원문 | 합성 테스트 프로젝트는 근거 조회와 정확한 원문 인용을 검증하는 가상 사례다. |
| 출처·버전 | `synthetic-source-test` / `synthetic-revision-1` |
| 원문 위치 | `synthetic-block-goal`, `[0, 43)` — Python 문자열의 Unicode code point 구간 |
| 근거 | `synthetic-evidence-goal` |
| 묶음·게시 세대 | `synthetic-bundle-test-1` / `synthetic-generation-1` |
| 모의 정책 | `synthetic-policy-v1` |

질문 두 개만 정확히 일치해 조회된다. 다른 질문은 빈 근거로 반환한다. 검색 품질을 검증하는 공급자가 아니다.
실패 입력과 기대 결과는 [테스트](tests/test_agent.py)에서 관리하며 조회 pack에 평가 정답을 넣지 않는다.
같은 원문 ID의 최신 내용으로 대체하지 않고 지정된 버전·block·구간을 조회하여 발췌 일치를 검사한다.

## 구현 흐름과 책임

1. 요청 형식·시험용 서버 신원·thread 접근을 검사한다. 거부되면 조회 0회다.
2. `KnowledgePort.retrieve`로 하나의 근거 묶음을 받고 `resolve`로 정확한 원문을 해석한다.
3. schema·정책 revision·공통 generation·근거 ID 중복·출처 버전·block·발췌·크기를 확인한다.
4. 빈 근거·충돌·부분 결과는 보류한다. 불일치나 조회 실패는 정제된 오류로 끝낸다.
5. gateway가 있으면 검증된 근거를 모델이 한 번 선택하고 후보를 검사한다. 없으면 전체 근거를 사용한다.
6. 검증된 발췌만 서버 템플릿으로 답한다. Graph는 `noop(preserve_view)`이며 claim마다 인용과 답변 part를 연결한다.
7. 단일 emitter가 연속 seq를 부여하고 terminal을 한 번 보낸다. 게시 중 취소·모의 철회는 결과 무효화 후 끝낸다.

[models.py](src/aims_agent/models.py)는 서비스 내부 실험 타입이며 wire 표식은 `aims.agent.synthetic.v0`이다.
기존 `aims.agent.v1`이나 검토용 `aims.agent.draft.v0`를 지원한다고 주장하지 않는다.
공동 `contracts/`나 PoC 생성 schema를 변경하지 않았다. [knowledge.py](src/aims_agent/knowledge.py)는
교체 가능한 조회 경계와 합성 공급자만 담고 수집·색인을 구현하지 않는다.

시험용 기본 예산은 실행 2초·조회/원문 해석 합계 5회·발췌 합계 4,000자이며 정리 유예는 별도다. 운영 SLO가 아니다.
비민감 run ID와 정제된 오류만 내보내며 내부 예외·자격증명은 이벤트에 넣지 않는다.

## 취소와 작업 정리

| 발생 상황 | 실행 결과 |
|---|---|
| 조회·원문 해석·모델 공급자만 자체 취소됨 | `run.error(dependency_unavailable)`. 호출자를 취소하지 않음 |
| 실행 전체 취소 신호를 받음 | 공급자에 취소를 요청하고 정리 유예 후 `run.cancelled` |
| 실행 deadline 초과 | 공급자에 취소를 요청하고 정리 유예 후 `run.error(timeout)` |
| 연결 종료 등으로 호출자 task 자체가 취소됨 | 정리 유예 후 `CancelledError`를 상위 호출자에 전달. terminal을 새로 만들지 않음 |

[ProviderTasks](src/aims_agent/provider_tasks.py)는 같은 이벤트 루프에서 실행하는 run들이 공유한다.
기본값은 **정리 유예 100ms, 미완료 공급자 task 최대 16개**다. 실행 중인 작업과 취소 후 정리 중인 작업을
함께 센다. 상한에 도달하면 공급자를 호출하기 전에 `dependency_unavailable`로 거절하고,
작업이 실제로 끝나면 그 자리를 반환한다. 정리 중인 작업에 취소를 반복해서 보내지 않는다.

호출자는 CLI 실행 수명 또는 향후 서버 lifespan에 소유자 하나를 두고, 각 run에 전달한다.
run마다 새로 만들면 여러 run을 합친 상한을 지킬 수 없다. 아래 예시는 준비된 요청·신원·공급자를 사용한다.

```python
from aims_agent.provider_tasks import ProviderTasks
from aims_agent.runner import run_agent

async with ProviderTasks() as provider_tasks:
    async for event in run_agent(request, identity, knowledge, provider_tasks=provider_tasks):
        print(event.to_sse(), end="")
```

정리 유예가 지나도 소유자는 task 참조를 유지한다. 늦은 반환 값은 게시하지 않고, 늦은 예외도 회수하되
내부 메시지나 원문을 이벤트·로그에 넣지 않는다. `pending_count`로 미완료 수를 확인할 수 있다.
종료 시 `aclose()` 또는 `async with`의 종료가 새 작업을 막고, 남은 작업 전체에 한 번의 정리 유예를 준다.
그 뒤에도 `pending_count > 0`이면 정리가 끝난 것이 아니다. 이벤트 루프가 살아 있는 동안 추적을 유지한다.

이벤트 루프가 정상적으로 진행되는 조건에서 실행 deadline 뒤 최대 정리 유예만큼 기다릴 수 있다.
**terminal 전송은 실행의 논리적 종료이며 공급자 작업의 물리적 종료를 보장하지 않는다.**
취소를 무시하는 coroutine, 이벤트 루프를 막는 동기 코드, `asyncio.run()`의 최종 정리까지 강제로
끝내지는 못한다. CLI 프로세스의 강제 종료 시한이나 운영 worker 재시작 정책은 별도 범위다.

## 코드 읽는 순서

한 질문이 들어와 답변이 끝나는 경로부터 읽는다. 실행할 때는 [실행과 검증](#실행과-검증)의 기본 질문을 사용한다.

1. [정상 흐름 검사](tests/test_agent.py)의 `test_answer_is_resolved_quote_with_matching_claim_and_citation`: 입력·기대 이벤트·인용 결과를 먼저 확인한다.
2. [CLI 진입점](src/aims_agent/__main__.py): 요청·시험용 신원·공급자를 만들고 작업 소유자의 수명을 연다.
3. [run_agent](src/aims_agent/runner.py): 조회 → 원문 검증 → 보류 판정 → 선택적 모델 호출 → 답변 게시 순으로 읽는다.
   `check_run_active`는 실행 조건, `call_provider`는 공통 작업 수명, `call_knowledge`는 조회 호출 예산, `make_event`는 순번을 맡는다.
4. [models.py](src/aims_agent/models.py)와 [knowledge.py](src/aims_agent/knowledge.py): 근거·원문·이벤트 형태와 `retrieve`/`resolve`가 반환하는 내용을 대조한다.
5. 모델 연결은 [answers.py](src/aims_agent/answers.py)의 최소 입력·후보 검증 → [AoldaGateway](src/aims_agent/aolda_gateway.py)의 HTTP 요청 → [모델 실행 검사](tests/test_model_run.py)와 [HTTP adapter 검사](tests/test_aolda_gateway.py)를 읽는다.
6. 취소를 수정할 때 [runner.py](src/aims_agent/runner.py)의 `_await_provider` → [ProviderTasks](src/aims_agent/provider_tasks.py) → [작업 수명 검사](tests/test_provider_lifecycle.py)를 읽는다. 실행 종료와 공급자 정리 완료는 다르다.

## 수정할 파일 찾기

| 바꾸려는 동작 | 먼저 열 파일 | 함께 확인할 것 |
|---|---|---|
| 질문 입력·CLI 실행 | [__main__.py](src/aims_agent/__main__.py) | `RunRequest`, [test_cli.py](tests/test_cli.py)의 실제 CLI 실행 |
| 서버 실행 ID 전달·기본 ID 생성 | [runner.py](src/aims_agent/runner.py)의 `run_agent` 시작부 | [test_agent.py](tests/test_agent.py)의 ID 보존·잘못된 입력 거부 검사 |
| 요청·근거·인용·이벤트의 필드와 제약 | [models.py](src/aims_agent/models.py) | [test_agent.py](tests/test_agent.py)의 요청 거부·출처 검증·SSE 왕복 검사 |
| 조회 공급자와 원문 해석 | [knowledge.py](src/aims_agent/knowledge.py) | `KnowledgePort`, 합성 결과 복사 격리·출처 대체 거부 검사 |
| HTTP 요청·신원 확인·접수·앱 수명 | [app.py](src/aims_agent/app.py) | [test_http.py](tests/test_http.py)의 헤더 전 검증·실제 ASGI 프레임 검사 |
| Uvicorn 실행·종료 전 취소 | [server.py](src/aims_agent/server.py) | [test_server.py](tests/test_server.py)의 실제 loopback 종료·늦은 공급자 추적 |
| 실행 소유자·취소·종료 기록 | [run_registry.py](src/aims_agent/run_registry.py) | [test_run_registry.py](tests/test_run_registry.py)의 접근 거부·만료·수용 상한 |
| SSE 전송·write timeout·disconnect | [http_stream.py](src/aims_agent/http_stream.py) | [test_http_lifecycle.py](tests/test_http_lifecycle.py)의 전송·종료 경쟁과 작업 정리 |
| 모델 입력·선택 결과·근거 참조 검사 | [answers.py](src/aims_agent/answers.py) | [test_model_run.py](tests/test_model_run.py)의 후보·인용·모델 호출 차단 검사 |
| AOLDA 설정·HTTP·응답 판정 | [aolda_gateway.py](src/aims_agent/aolda_gateway.py) | [test_aolda_gateway.py](tests/test_aolda_gateway.py)의 실제 adapter와 메모리 transport 검사 |
| 조회 순서·보류 판단·답변 게시·예산 | [runner.py](src/aims_agent/runner.py) | [test_agent.py](tests/test_agent.py)의 정상·실패 이벤트 순서와 게시 후 무효화 |
| timeout·취소 후 정리·동시 공급자 수 | [provider_tasks.py](src/aims_agent/provider_tasks.py), [runner.py](src/aims_agent/runner.py)의 `_await_provider` | [test_provider_lifecycle.py](tests/test_provider_lifecycle.py)의 제한된 정리 대기·늦은 완료·용량 회복 |
| 합성 질문과 원문 | [synthetic.json](src/aims_agent/fixtures/synthetic.json) | 원문 구간·발췌·버전 일치. 평가 기대값은 테스트에 유지 |

실험용 HTTP 요청·SSE·전체 취소를 구현했다. 운영 인증·실제 조회 클라이언트는 아직 없다.
새 책임을 어디에 붙일지는 [제품 개발 안내](../../docs/development/product-agent.md#읽고-수정하기-위한-구조)를 따른다.

## 현재 제한과 다음 단계

이번 단위는 제품 Agent 구현 위치에 있는 독립 Python package다. PoC runtime이나 기존 환경 설정을 의존하지 않는다.
모델은 근거를 선택하고 서버가 정확한 발췌를 게시한다. 자유 요약이나 답변 의미 품질을 검증한 단계는 아니다.

- 실제 Knowledge adapter와 운영 identity/문서 ACL·원문 철회 정책을 연결해야 한다.
- HTTP/SSE·write timeout·run registry·소유 검사·전체 취소는 단일 프로세스 시험 범위로 구현했다. 운영 인증이나 다중 worker 지원을 뜻하지 않는다.
- `/explore` 연결·수신자 parser·원문 패널·Graph focus·Graph만 취소는 다음 단위다.
- 모의 정책 변경의 로컬 게시 fence만 검증한다. 분산 권한 철회, 완료 후 무효화, 배포·성능을 보장하지 않는다.
- 원문 URL·실제 승인/민감도 값을 꾸며 넣지 않는다. 공동 검토 후 실제 정책·출처·세대 계약에 맞춰 확장한다.

다음 구현의 첫 단위와 검증 기준은 [첫 후속 개발](../../docs/development/product-agent.md#첫-후속-개발)에 있다.
실행 ID·선택적 LLM·HTTP/SSE·전체 취소를 로컬 구현했다. 다음은 화면 연결이며,
실제 조회 공급자가 준비되면 출처·권한·세대 계약을 맞춰 adapter를 연결한다.

## 로컬 검증 기록

2026-10-15 최초 구현 검증, Python 3.14.7·Pydantic 2.13.4의 기존 설치 환경으로 실행했다.

- Agent 검사 43개: 정상 발췌·빈 근거·거부·출처/세대/원문 오류·부분 결과·충돌·예산·timeout·취소·모의 철회·이벤트 검사.
- 기존 PoC backend 검사 200개 통과. 기존 Starlette/AnyIO deprecation 경고 1개.
- 전체 Python lint·의존성 일치·문서 링크 검사 통과.
- 독립 wheel에 합성 fixture가 포함되며 wheel만 import해 정상 6개·보류 3개의 UTF-8 SSE 프레임을 확인했다.

제한 실행 환경의 asyncio 검사는 멈춰 일반 Windows 사용자 컨텍스트에서 검증했다.
첫 비격리 wheel 빌드는 기존 환경의 setuptools 부재로 실패했고, 임시 격리 빌드 환경에서 성공했다.
새 빈 가상환경 설치·실제 파이프라인·운영 인증·LLM·UI·GitHub CI는 이번 검증 대상이 아니다.

2026-10-15 취소 처리 수정의 로컬 재검증:

- Agent 검사 65개 통과. 공급자 자체 취소와 호출자 취소를 구분하고, 정리 gate가 닫힌 상태에서 실행이 끝나는지 확인했다.
- 늦은 정상 반환·예외 회수, 상한 도달 시 호출 차단과 용량 회복, 반복 취소, 애플리케이션 종료의 제한된 정리 대기를 확인했다.
- 전체 Python lint·문서 링크 25개 문서·`git diff --check` 통과.
- 임시 복사본의 offline wheel에 작업 소유자와 fixture가 포함되며 독립 CLI에서 정상 6개·보류 3개 SSE 프레임을 확인했다.
- 별도 임시 복사본에서 공급자 취소 구분을 제거하면 회귀 검사 2개, 정리 대기를 무제한으로 되돌리면 12개가 실패했다. 수정본 검사는 모두 통과했다.

위 결과는 로컬 검증 기록이며, GitHub CI는 해당 head에서 별도로 확인한다.

2026-10-15 서버 실행 ID 전달의 로컬 검증:

- Agent 검사 80개 통과. 서버 ID 보존, 생략·`None`의 자동 생성, 잘못된 ID의 게시·조회 전 거절과 기존 취소 수명을 확인했다.
- 실제 `python -m aims_agent`를 별도 프로세스로 실행해 기본 질문의 6개 이벤트·인용과 미지 질문의 3개 이벤트·보류를 확인했다. 두 경우 모두 UTF-8 SSE·연속 순번·자동 생성 run ID를 검사했다.
- 검사에는 이 작업 사본의 `src`를 명시했다. 제한 환경에서 멈춘 asyncio 검사 이력을 따라 일반 Windows 사용자 환경에서 실행했다.

이 시점에는 HTTP·registry를 구현하기 전이었다. 위 결과는 원격 CI 실행 결과가 아니다.

2026-10-15 선택적 LLM 연결의 로컬 검증:

- Agent 검사 153개 통과. 기존 CLI·서버 ID·SSE와 모델/읽기 도구 대기 중 취소·timeout·권한 변경·오류를 확인했다.
- 모델의 없는 ID·중복·빈 선택·자유 문장·도구 호출, HTTP 오류·redirect·미완료·과대 응답을 거절했다. 외부 HTTP를 차단한 메모리 transport 검사다.
- 취소를 무시한 모델의 늦은 결과는 게시하지 않고 task 소유자가 정리까지 추적한다. 기본 CLI가 선택적 모델 모듈을 import하지 않는 것도 별도 프로세스로 확인했다.
- **실제 AOLDA 호출 1건 성공.** 기존 프로젝트의 AIMS 전용 키와 이 패키지의 합성 질문·발췌만 사용했다. `run.completed(answered)`, 연속 6개 이벤트, 미완료 task 0개를 확인했다. 키·모델 원문은 검증 출력에 남기지 않았다.
- Agent lint·의존성 일치·문서 링크 26개 문서·`git diff --check`를 확인했다.

실제 읽기 도구의 접속·운영 인증·내부 자료 전송·자유 요약 품질·HTTP 서버·GitHub CI는 이번 검증에 포함하지 않았다.

2026-10-15 HTTP/SSE 연결의 로컬 검증:

- Agent 전체 217개 통과. 기존 CLI와 선택적 LLM 경로의 회귀도 포함했다.
- 실제 ASGI send/receive에서 헤더·첫 프레임 도착, 소유자 취소·다른 사용자 거부, disconnect·전송 시간 초과·두 실행 격리·서버 종료를 확인했다.
- registry의 종료 기록 만료·상한과 중복 취소·ID 충돌, AnyIO 반복 취소·늦은 공급자 결과의 소유를 확인했다.
- 실제 loopback Uvicorn에서 정상 SSE·취소 POST·정상 종료 후 활성 run·미완료 공급자 0개를 확인했다.
- 실행 방법과 상세 범위·한계는 [HTTP 검증 기록](../../docs/development/agent-http.md#검증과-한계)을 따른다. 운영 인증·실제 파이프라인·proxy·UI·원격 CI는 이번 검증 대상이 아니다.
