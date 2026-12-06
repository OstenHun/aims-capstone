# AIMS-14 PoC fixture pack

> 요약: AIMS-14의 고정 시험용 Graph 데이터와 SRS AC-01~18 시나리오를 묶은 후보 팩입니다. 실제 내부 데이터·운영 계약·제품 승인 증거로 사용하지 않습니다.

상태: `candidate` · 합성 데이터 전용 · Plane `AIMS-14` 로컬 산출물

## 주제 색인

- [구성](#구성) · [경계](#경계) · [시나리오 범위](#시나리오-범위) · [실행 절차](./EXECUTION_GUIDE.md)
- [자동 검증](#자동-검증) · [후속 작업 인계](#후속-작업-인계)

## 구성

- [`graph-view-poc-v1.json`](./graph-view-poc-v1.json): 고정 Graph, 합성 출처, SRS 수용 시나리오.
- `dataset_id`: `aims-graph-view-poc-v1`
- `fixture_version`: `1.1.0` — 독립 리뷰의 재현성·근거·부정 입력 보완.
- `graph_generation`: `aims-demo-2026-08-18`
- Graph 규모: 노드 9개, 관계 7개, 합성 출처 3개.
- 출처 URL은 모두 IANA 예약 도메인인 `example.invalid`만 사용한다.
- `sources.passages`와 `provenance`: 각 노드·관계의 원문 버전·근거 위치·명시/추론 구분.
- `policy_profiles`, `state_profiles`, `run_profiles`: 권한 상태·캐시·사용자 맥락과 경쟁 실행의 고정 입력.
- `attack_cases`: 원문 주입, 원문/노드/관계 HTML, schema 밖 명령, 허용되지 않은 ID·visible context 7종.
- `scenarios.steps`: AC-01~18의 순서·주입 위치·관찰 절차. 운영 API 이벤트 정의가 아니다.

이 파일의 Graph·출처 projection은 `/explore`가 로컬 API를 통해 읽는다. `scenarios.steps`와 acceptance driver는 준비된 시험 입력이며, 앱 전체 수용 시험의 실행·통과 결과는 아니다.

## 경계

실제 자료는 저장소에 포함하지 않는 별도 로컬 팩이며, 합성 fixture의 계약·원문 resolver와 자동으로 섞이지 않는다. 운영자가 백엔드의 명시적 opt-in과 절대 경로 설정으로 선택할 때만 사용할 수 있다.

- 이 팩은 SRS가 허용한 고정 시험 데이터 기반 UX·기술 검증에만 사용한다.
- 실제 Notion 문서, 실제 사용자 질문, 실제 ACL, 자격증명, LLM 호출, 운영 URL은 포함하지 않는다.
- `candidate`는 SRS·PRD·API 계약 승인이나 제품 완료를 의미하지 않는다.
- `SRS-AC-08`의 부분 결과 동작은 `OD-005`와 API partial-result 계약이 닫히기 전 `blocked`로 유지한다.
- 합성 ACL 장애·철회 시나리오는 누출 방지 UI와 상태 전이를 검증할 뿐 실제 권한 통합 증거가 아니다.
- 출처의 `status=approved`는 `policy_scope=simulated_approval_only` 안의 시험 값이다. 실제 문서 승인으로 해석하지 않는다.
- `negative_markers`와 정책·초기 상태는 테스트 드라이버 전용이다. 통째로 앱 응답이나 일반 로그에 보내지 않는다.

## 시나리오 범위

| 범위 | 시나리오 | 다음 소유 작업 |
|---|---|---|
| Graph 탐색·필터·사용자 우선·원문 왕복 | AC-02, 04, 05, 14 | AIMS-15 |
| 답변·Graph 동기화·실패·격리·안전 | AC-01, 03, 06–13, 18 | AIMS-16 |
| 접근성·동작 축소 | AC-15–17 | AIMS-17 |

`readiness=automatable_now`는 현재 합성 환경에서 자동화 가능한 후보이고, `manual_now`는 브라우저·보조기술을 포함한 수동 절차가 필요한 후보다. `blocked`는 제품 동작 결정을 기다리는 항목이다.

분류는 자동화 후보 12개·수동 후보 5개·결정 차단 1개다. 앱 실행 결과는 모두 `execution_status=not_run_in_application`이며 이 팩의 구조 검사가 통과해도 값을 바꾸지 않는다. 실제 앱 연결과 실행 증거는 AIMS-15~17이 기록한다. `expected_node_ids`는 선택/포커스 대상이므로 빈 배열을 화면 전체 삭제로 해석하지 않고 `graph_effect`와 함께 읽는다.

AC-07은 허용 근거가 있고 관계 대상만 없는 사례다. 기존 `graph.noop → show_overview/reset`은 사용자 맥락 보존과 다르다. 공통 요구는 기존 선택·필터·viewport 유지이며, AIMS-16에서 기존 동작과의 차이를 검증한다. 이 팩은 새 wire 이벤트나 OD-005 화면 전략을 확정하지 않는다.

## 자동 검증

백엔드 테스트는 fixture 구조, ID 유일성, 관계 endpoint, 출처 버전·passage, 명시/추론 근거, 비어 있지 않은 권한 철회 전제와 AC-01~18 참조를 검사한다. 출처 중복·캐시 누락·철회 후 grant 잔존 등의 변형 데이터가 거부되는 회귀 검사도 포함한다. 명령 3종은 실제 PoC schema/catalog 경계에 주입한다.

```powershell
Set-Location prototype/aims-graph-view-agent/backend
.\.venv\Scripts\python.exe -m pytest
```

프런트엔드 테스트는 JSON과 TypeScript Graph의 노드 의미·좌표와 관계 endpoint·유형·label까지 비교한다. 기존 노드로 잘못 연결한 관계와 변경된 summary를 잡는 회귀 검사를 포함한다. 테스트 전용 원문 resolver의 버전·위치·권한 재확인과 schema 밖 명령 거부도 검사한다.

```powershell
Set-Location prototype/aims-graph-view-agent/frontend
npm test
npm run typecheck
```

실제 수행 결과는 명령 출력과 현재 작업 보고에서 구분한다. 과거 검증 기록은 현재 통과 증거를 대신하지 않는다.

이 검사는 UI의 캐시 제거, 화면 낭독, HTML 비실행, 실제 권한 전파 또는 LLM 주입 방어의 통과 증거가 아니다. 해당 결과는 [실행 절차](./EXECUTION_GUIDE.md)의 관찰값을 실제 앱에서 수집해야 한다.

## 후속 작업 인계

- AIMS-15: Graph 탐색·필터·선택·원문 왕복에서 이 팩을 공통 입력으로 사용한다.
- AIMS-16: 질문별 deterministic event와 답변·Graph 동기화 결과를 이 시나리오 ID에 연결한다.
- AIMS-17: 키보드, 화면 낭독기, reduced motion 및 성능 실행 결과를 같은 dataset/generation에 연결한다.
- 런타임 승격 시 JSON을 유일한 데이터 원본으로 만들거나 생성 절차를 추가해 프런트·백엔드 중복 상수의 drift를 막는다.
- 실제 Notion 자료의 활용 범위와 현재 미확인 사항은 [실제 자료 적용](./EXECUTION_GUIDE.md#실제-notion-자료-적용)에서 확인한다.
- 실제 자료용 팩은 별도 dataset/generation으로 유지하며 이 합성 팩이나 기본 런타임 입력에 합치지 않는다.
