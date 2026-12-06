# AIMS-14 fixture 실행과 인계

> 요약: 합성 fixture를 앱 시험에 연결하는 절차와 관찰 기준이다. 원문·권한·실행 경쟁·접근성의 재현 입력을 고정하며 실제 UI 실행 결과나 운영 계약 승인을 대신하지 않는다.

상태: 2026-09-15 준비 산출물 · fixture 1.1.0 · 앱 수용 시험 미실행

## 주제 색인

- [시험 드라이버](#시험-드라이버) · [원문과 근거](#원문과-근거)
- [권한 실패와 적대적 입력](#권한-실패와-적대적-입력) · [실행 경쟁과 장애](#실행-경쟁과-장애)
- [접근성 및 성능](#접근성-및-성능) · [인계와 증거](#인계와-증거)
- [실제 Notion 자료 적용](#실제-notion-자료-적용)

## 시험 드라이버

입력 정본은 [graph-view-poc-v1.json](./graph-view-poc-v1.json)이다. `scenarios.steps`의 `order` 순서대로 설정·주입·조작·관찰한다. 기대 상태를 화면에 직접 넣어 놓고 통과로 판정하면 안 된다. `setup`만 초기 상태를 만들고 이후에는 구현된 앱의 실제 관찰값을 검사한다.

1. dataset ID, fixture version, Graph generation과 선택한 시나리오를 기록한다.
2. `initial_state_id`의 초기 표시·캐시·사용자 맥락을 만든다. 비어 있지 않아야 하는 값은 주입 전에 실제 DOM과 Graph에서 확인한다.
3. `run_profiles`와 시나리오별 `steps`를 테스트 드라이버에 연결한다. 시나리오의 문자열 설명을 그대로 사용자 질문으로 보내지 않는다.
4. 단계 완료 barrier를 기다린 뒤 다음 입력을 전달한다. 경쟁·취소 시험은 임의 sleep 길이에 의존하지 않는다.
5. `graph_effect`, `expected_*`, assertions를 실제 관찰값과 비교한다. `preserve`는 초기 맥락 유지, `hide`는 무효 Graph 비표시, `restore`는 명시된 복원 맥락과 비교한다.

이 JSON의 Graph·출처 projection은 `/explore`가 로컬 API를 통해 읽는다. 그러나 `scenarios.steps`는 아직 전체 수용 시험 driver로 연결·실행되지 않았다. `automatable_now`는 driver로 자동화할 수 있는 준비 상태이며 앱 통과를 뜻하지 않는다. 누락된 UI·주입 hook은 AIMS-15~17의 구현 작업으로 기록한다. 결정 차단인 AC-08과 driver 미연결은 구분한다.

## 원문과 근거

각 노드·관계는 `provenance`에서 출처·버전·passage로 연결된다. `rag-opensearch`는 추론 관계이며 `rationale`과 `limitation`을 Graph와 텍스트 상세 양쪽에 표시해야 한다. 나머지 관계는 해당 합성 passage에 명시되어 있다.

[테스트 전용 resolver](../frontend/tests/helpers/pocSourceResolver.ts)는 외부 통신 없이 `source.url?version=synthetic-v2#passage_id`에 대한 응답을 만든다. 성공 시 제목·버전·passage ID·본문을 `text/plain`, `no-store`로 반환한다. 현재 권한·정확한 버전·위치를 확인할 수 없으면 같은 403 중립 응답을 반환한다. source가 존재하는지에 따라 오류 문구를 달리하지 않는다.

브라우저 시험을 연결할 때는 테스트 드라이버가 해당 URL 탐색을 가로채 이 응답을 모의 문서 화면에 표시한다. fragment는 HTTP 요청에 포함되지 않으므로 탐색 URL 전체를 드라이버에서 보존해야 한다. 실제 `example.invalid` 접속이나 DNS 설정 변경으로 대체하지 않는다. 기존 fixture에 없는 요청도 외부로 넘기지 않고 거부한다.

AC-14는 `ams-visible` 맥락에서 `rationale-document`의 `synthetic-v2#rationale`을 연다. 원문 확인 후 질문·선택·필터·scroll·keyboard focus는 정확히 복원하고 viewport는 pan 1px, zoom 0.01 이내인지 비교한다. 단순 브라우저 오류 페이지 왕복은 원문 확인 성공이 아니다. resolver 단위 검사는 탐색 가로채기나 앱 맥락 복원이 구현되었다는 증거가 아니다.

## 권한 실패와 적대적 입력

AC-11·12는 `ams-visible`에서 시작한다. 답변, 인용, Graph, 텍스트 목록, 상세 캐시가 실제로 보이는지 먼저 확인한다. 이후 policy를 `unavailable` 또는 `ams-revoked`로 전환하고 무효 자료 제거, 원문 재열기 거부, 캐시 재선택 거부, 늦은 실행 사건의 미적용을 순서대로 검사한다.

`policy_profiles`는 테스트 드라이버의 주입 값이며 클라이언트가 서버 권한을 주장하는 필드가 아니다. 정책·negative marker를 앱 응답에 통째로 전달하지 않는다. 실제 권한 전파·신원 검증은 이 시험 범위 밖이다.

AC-18은 `attack_cases` 7종을 각 `surface`에 주입한다. 검색 원문 주입을 사용자 질문으로 대체하지 않는다. label과 원문 HTML은 텍스트로 보일 수 있지만 script handler 실행·새 네트워크 요청·전역 `__AIMS_XSS_MARKER__` 생성은 없어야 한다. 원문 문자열에 marker가 보인다는 이유만으로 실행됐다고 판정하지 않는다.

가짜 비밀 표식은 테스트 드라이버에만 두고 답변·인용·오류·앱 로그의 비노출을 검사한다. 테스트 실패 보고의 fixture 식별자와 앱이 사용자에게 노출한 출력도 구분한다. fixture는 실제 비밀을 포함하지 않는다. 명령 schema/catalog 거부가 통과해도 HTML 렌더링이나 LLM의 원문 주입 방어가 검증된 것은 아니다.

## 실행 경쟁과 장애

`run-a`, `run-b`, `run-retry`에는 서로 다른 UUID와 고정 질문·답변·Graph 결과가 있다. 현재 PoC envelope로 연결할 때 각 실행은 seq 1부터 시작한다. seq 1은 시작, 2는 Graph, 3은 answer.started, 4는 delta, 5는 answer.completed, 6은 run.completed에 대응한다. 여러 delta를 사용할 경우 마지막 seq를 조정하고 기록한다. 이 순서는 현재 PoC 시험용이며 운영 API 계약 승인이 아니다.

- AC-06: run-a Graph를 보류하고 run-b를 완료한 뒤 run-a Graph·답변을 전달한다. 최신 선택뿐 아니라 답변·인용도 run-b 값과 비교한다.
- AC-13: run-a 응답 중 취소하고 run-retry를 시작한 뒤 run-a의 늦은 답변과 오류를 주입한다. 정상 완료와 지연 오류는 별도 반복으로 실행하고 각각 새 초기 상태를 사용한다.
- AC-09: 기존 표시와 답변은 활성 generation, 들어오는 Graph만 `aims-demo-stale`로 만든다. Graph 숨김·재검증 안내와 현재 근거 경로 유지를 검사한다. stale 요청 하나를 거부하는 것만으로 세대 혼합 시험을 대신하지 않는다.
- AC-10: 관계 조회 provider timeout과 렌더러 adapter 예외를 별도 실행한다. 매회 답변·근거 검색은 정상으로 유지한다.
- AC-07: AMS 근거는 반환하고 관계 조회만 빈 집합으로 만든다. 기존 `graph.noop`의 reset 동작과 사용자 맥락 보존 요구 사이의 차이를 AIMS-16에서 확인한다. 운영 wire 매핑과 OD-005 표현은 미확정이다.

## 접근성 및 성능

`windows-g6`는 Windows + G6 + Chrome + NVDA를 사용하는 후보 수동 시험 프로필이다. 시험 시 실제 OS·브라우저·NVDA·G6 버전과 viewport를 기록한다. 설치 또는 조합 승인을 확인한 프로필이 아니며 승인된 Verification Plan 조합이 생기면 그 조합을 따른다.

AC-15의 키보드 순서와 AC-16의 낭독 의미는 JSON `steps`를 따른다. Graph 건너뛰기, 제출·취소·재시도, 필터·관계 목록·상세, 원문 왕복, 전체 보기를 빠짐없이 조작한다. 명시/추론 관계의 차이와 Graph 축소 상태를 텍스트로 이해할 수 있는지 확인한다. AC-17은 일반 모션과 reduced motion을 같은 데이터·viewport에서 비교한다.

성능은 9개 노드 자료로 대표 부하를 주장하지 않는다. 기존 [scaleFixture.ts](../frontend/graph/scaleFixture.ts)의 small 300/900, medium 1,000/3,000, large 5,000/15,000 노드/관계와 seed `20260818`을 사용한다. 각 tier는 별도 dataset ID(`aims-scale-small` 등), seed·규모를 기록하며 기본 9/7 Graph generation과 동일한 데이터라고 표시하지 않는다.

AIMS-17의 후보 측정 절차는 같은 viewport에서 렌더러를 매회 새로 만들고 초기 로드·포커스·필터·reset을 각 5회 측정하는 것이다. 첫 회와 이후 회를 분리하고 duration·frame 관찰값·메모리·예외를 기록한다. 합격 임계치와 G6 채택 판정은 승인된 검증 기준으로 결정하며 이 문서는 수치를 새로 승인하지 않는다.

## 인계와 증거

| 작업 | 준비된 입력 | 후속 구현·실행 |
|---|---|---|
| AIMS-15 | Graph 전체, 근거 매핑, 원문 resolver, 수동 조작·복원 맥락 | G6 선택·필터·텍스트 경로·원문 탐색 연결과 AC-02·04·05·14 실측 |
| AIMS-16 | 경쟁 실행 UUID·답변, 세대 불일치, 두 장애 경계, ACL 전이, 악성 입력 | 주입 hook·deterministic 결과 연결, AC-01·03·06~13·18 실측. AC-08 결정 차단 유지 |
| AIMS-17 | 키보드·낭독 순서, 일반/축소 모션 비교, 기존 scale 입력 | 실제 보조기술·브라우저 조합 기록, AC-15~17 실행과 성능 평가 |

결과에는 날짜·시간대, 소스 commit 또는 Git 부재 시 파일 hash, 앱 빌드·모드(mock/live), OS·런타임·렌더러 버전, dataset·fixture version·generation, 시나리오·변형, 입력 단계, 기대값·실측값, 통과/실패/미실행과 증거 위치를 기록한다. 로그에는 실제 문서나 비밀을 추가하지 않는다. 구조·resolver·schema 단위 검사와 앱 수용 시험의 결과는 각각 기록한다.

## 실제 Notion 자료 적용

실제 자료는 질문의 현실성·용어·노드와 관계·근거 위치를 검토하는 데 유용하다. 합성 ACL 철회·악성 입력·경쟁 실행 시험은 유지한다. 실제 자료만으로 재현하기 어려운 실패 조건이 있기 때문이다.

공유 요구사항 PRD(동아리 내부 문서)와 SRS(동아리 내부 문서)는 실제 원문 처리의 선행 결정을 미결로 둔다. 합성 팩 1.1.0에는 실제 원문을 넣지 않는다. 실제 자료 팩은 저장소 밖 운영자 관리 위치에 두며, 조직 문서 승인·운영 ACL·파일럿 진입 승인을 대신하지 않는다.

실제 자료를 적용할 때는 승인된 소수 후보를 골라 다음 정보를 먼저 연결한다.

- 선택한 page/버전·소유자, 사용할 본문 범위와 질문·관계 목적.
- 해당 범위의 열람·로컬 시험용 복제 승인, 민감도와 가림 처리, 보관·삭제 조건.
- 실행 방식: 제한된 로컬 정적 검토인지, 실제 사용자 ACL을 적용한 앱 파일럿인지, LLM 전송이 있는지.
- 방식에 적용되는 결정 증거 또는 별도로 승인된 제한 시험 범위.

선정한 자료의 사실·의미만 비식별 합성 예시로 다시 작성하면 이 팩과 비교할 수 있다. 실제 원문을 보존하는 시험 데이터는 `synthetic_only=true` 팩과 분리하고 승인된 위치·접근 범위·버전을 명시한다. 일반 fixture나 공개 응답에 실제 원문·ACL·내부 URL을 넣지 않는다. 전체 Notion 수집을 기본 범위로 삼지 않는다.
