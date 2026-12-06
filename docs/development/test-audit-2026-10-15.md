# Agent 테스트 중복·구현 결합 점검

> 요약: Agent 테스트의 우선 개선 4건을 적용했다. 기존 사례를 유지하고 SSE 회귀 검사 7개를 추가해 전체 228개가 통과했다. 격리된 복사본의 결함 7종도 검출했으며 조건부 후보 2건은 보류한다.

## 주제 색인

- [범위와 증거](#범위와-증거) · [우선 개선 후보](#우선-개선-후보)
- [조건부 후보](#조건부-후보) · [유지해야 할 유사 검사](#유지해야-할-유사-검사)
- [적용 순서와 완료 조건](#적용-순서와-완료-조건) · [적용 결과와 검증](#적용-결과와-검증)

## 범위와 증거

- 기준일: 2026-10-15. 로컬 `feature/agent-http-sse`, HEAD `efafc00`에서 테스트 소스를 읽었다.
- 범위: `services/agent/tests`의 9개 `test_*.py`, `http_helpers.py`, `conftest.py`와 관련 구현·계약 문서.
- 제외: 기존 Graph View PoC frontend/backend, 문서 검사기, 개인자료 integration 테스트의 전체 감사.
- 함수 82개를 정적으로 확인했고, 아래 수집 명령으로 매개변수 확장 후 221개 사례를 확인했다. **수집은 테스트 통과가 아니다.**
- 최초 점검 때는 코드 변경·전체 suite 실행 없이 후보를 작성했다. 이후 적용·실행 결과는 [적용 결과](#적용-결과와-검증)에 기록한다. 원격 리뷰·CI 상태는 이 문서의 평가 범위가 아니다.

```powershell
python -B -m pytest --collect-only -q -c services/agent/pyproject.toml services/agent/tests -p no:cacheprovider
```

실제로는 기존 backend 가상환경의 Python을 사용했다. 현재 작업 사본의 `pyproject.toml`이 `src`를 지정했다.
수집 결과는 agent 58, gateway 40, CLI 4, HTTP 38, HTTP 수명 9, 모델 실행 33, 공급자 수명 20, registry 15, 서버 4다.
[이전 검증 기록](../../services/agent/README.md#로컬-검증-기록)의 217개를 현재 수치로 덮어쓰지 않는다.

Graphify는 Agent Python 구현 13개 파일만 새로 추출했다. 원본 그래프는 174 nodes·518 edges였으며
HEAD·dirty 상태·파일 SHA-256을 로컬 보조 산출물에 기록했다. 질의 결과는 예산으로 일부 잘렸으므로
관계의 완전성 증거로 쓰지 않고, 아래 판단은 현재 함수 본문과 단정을 직접 확인했다.

앞으로의 공통 판단은 [테스트 추가·유지·축소 기준](testing-policy.md)을 따른다.

## 우선 개선 후보

아래 설명과 행 번호는 최초 점검 당시 HEAD `efafc00` 기준이다. T-01~04의 후속 적용 상태는 문서 끝에 별도로 기록한다.

### T-01 시작 전 취소 검사의 본문 중복

위치: [test_agent.py](../../services/agent/tests/test_agent.py), `test_server_run_id_is_preserved_when_cancelled_before_start` (117행),
`test_precancelled_run_makes_no_calls` (266행).

두 검사 모두 미리 설정한 취소 신호를 전달하고 조회 0회, `run.cancelled` 하나, 올바른 이벤트 순서를 확인한다.
첫 검사는 명시한 서버 ID 보존까지 확인하고 두 번째는 기본 ID 생성 경로를 지난다.
완전히 같은 사례 두 개는 아니지만 준비·실행·공통 단정이 중복된다.

**제안:** 하나의 테스트 함수에서 ID 생략/명시를 매개변수화한다. 두 실행 사례는 남기고 명시 ID의 보존 단정을 유지한다.
기본 ID 생성의 형식·새 값 검사는 기존 `test_omitted_or_none_run_id_generates_a_fresh_id`가 담당한다.
공급자 호출 0회·단일 terminal·연속 순번 검사를 빼지 않는다.

검출 근거는 두 본문의 직접 대조다. 통합본 실행 전에는 동등성 검증 완료로 보지 않는다.
감축 대상은 중복 본문이며 실행 사례 수를 줄이는 것이 목표가 아니다.

### T-02 복사 격리 검사가 fixture 길이 43에 결합

위치: [test_agent.py](../../services/agent/tests/test_agent.py),
`test_fake_lookup_results_cannot_mutate_the_pack_or_reuse_bundle_id_for_empty_results` (149행), 특히 156행.

첫 조회 결과의 `locator.end`를 `999`로 바꾸고 재조회 결과가 `43`인지 검사한다.
검사의 목적은 조회 결과를 수정해도 다음 조회가 오염되지 않는지 확인하는 것이다.
fixture 내용을 정상적으로 갱신해 길이가 달라져도 이 검사까지 고쳐야 한다.

**제안:** 첫 결과를 수정하기 전에 locator를 복사해 기대값으로 보관하고, 원래 값과 다른 end를 넣은 뒤 재조회 locator와 비교한다.
빈 결과의 evidence와 별도 bundle ID 단정은 유지한다. `deepcopy`를 제거했을 때 수정 결과가 다음 조회에 새어 나오는 오류를
계속 잡아야 한다.

이것은 독립 정답을 모두 제거하자는 제안이 아니다. 정확한 합성 발췌·위치의 정답은
[CLI 검사](../../services/agent/tests/test_cli.py)의 `EXPECTED_QUOTE`와 `test_default_question_prints_quoted_answer_with_citation`,
[fixture 설명](../../services/agent/README.md#합성-데이터의-실제-값)에 남긴다.

### T-03 캐시 제거 결과 대신 내부 딕셔너리 순서를 검사

위치: [test_run_registry.py](../../services/agent/tests/test_run_registry.py),
`test_finished_record_cap_evicts_oldest_and_does_not_evict_active_run` (68행), 특히 75행.

`list(registry._finished)`가 특정 ID 순서인지 직접 검사한다. 검사가 지켜야 하는 것은 내부 컬렉션 형태가 아니라
상한 초과 시 가장 오래된 완료 기록만 제거되고 나머지 기록과 활성 실행이 유지되는 동작이다.

**제안:** `finished_count == 2`, 가장 오래된 ID의 취소 요청은 `run_unavailable`, 남은 완료 ID는 각각
`already_terminal`, 활성 ID는 `cancel_requested`인지 공개 메서드로 확인한다.
잘못된 항목 제거·전체 캐시 삭제·활성 실행 제거를 각각 계속 검출할 수 있다.

같은 파일 59행의 `vars(registry._finished[...])`는 별도 판단이다. 그 단정은 질문·답변을 보관하지 않고
주체·thread·종료 시각만 보관한다는 [현재 요구](agent-http.md#취소와-전송-수명)를 보호하므로 단순히 private 접근이라는 이유로 삭제하지 않는다.

### T-04 HTTP 도우미가 전송 청크와 SSE 이벤트를 동일시

위치: [http_helpers.py](../../services/agent/tests/http_helpers.py), `Exchange.send` (57행), 특히 64~65행.

매 `http.response.body`를 즉시 decode한 뒤 JSON 이벤트 하나로 해석한다.
현재 [RunStreamResponse._frames](../../services/agent/src/aims_agent/http_stream.py)가 한 번에 한 이벤트를 보내기 때문에 맞지만,
같은 응답 바이트를 나누거나 합친 전송을 도우미가 수용하지 못한다.
ASGI는 여러 body 값을 이어 붙여 응답 본문을 구성한다고 정의한다.
[ASGI Response Body 명세](https://asgi.readthedocs.io/en/stable/specs/www.html#response-body-send-event)

제품 코드를 변경하지 않고 `Exchange.send`에 같은 합성 SSE 바이트를 세 방식으로 주입해 재현했다.
`before_send` 없는 도우미의 coroutine을 동기적으로 끝까지 진행했으며 서버·외부 네트워크는 사용하지 않았다.

| 전달 방식 | 연결한 전체 바이트 | 현재 도우미 결과 |
|---|---|---|
| body마다 이벤트 1개 | 동일 | started·cancelled 두 이벤트 해석 |
| 두 이벤트를 body 1개로 전달 | 동일 | `ValidationError` |
| 첫 이벤트를 7바이트에서 나눠 전달 | 동일 | `IndexError` |

**제안:** bytes를 누적하고 완성된 SSE 프레임만 순서대로 해석한다. 프레임 완성 전에 UTF-8을 decode하지 않는다.
현재 출력 형식에 필요한 작은 도우미로 유지하고 범용 SSE 라이브러리를 새로 만들지는 않는다.
순번·ID·종료 단정과 첫 이벤트를 즉시 관찰하는 성질은 유지한다. 응답 전체를 모은 뒤 검사하는 방식으로 바꾸지 않는다.

이 재현은 테스트 도우미의 결합을 증명한다. 현재 서버가 잘못된 SSE를 보내거나 실제 UI 파서에 같은 문제가 있다는 증거는 아니다.
도우미 수정 시 `before_send`로 전송 시점을 붙잡는 경쟁 검사도 그대로 동작하는지 확인해야 한다.

## 조건부 후보

### T-05 이벤트 루프 전체 작업 수 1개 단정

위치: [test_agent.py](../../services/agent/tests/test_agent.py) 258·320·337·362행,
[test_provider_lifecycle.py](../../services/agent/tests/test_provider_lifecycle.py) 115·174·211행.

`len(asyncio.all_tasks()) == 1`은 작업 누수를 찾지만, 해당 실행과 무관한 정상 백그라운드 task가 있어도 실패한다.
현재는 검사별 `asyncio.run`으로 루프를 격리하므로 이 조건이 유효하다. **지금 삭제할 중복으로 판정하지 않는다.**

공유 루프나 계측 task를 도입할 때만 시작 전 task 집합 대비 새 미완료 task, 공급자의 완료 신호,
`pending_count == 0`, 미회수 예외 0개로 검사 범위를 조정한다. `pending_count`만 남기면 추적에서 빠진 누수를 놓칠 수 있다.
정상 배경 task에는 통과하고 의도적으로 누수시킨 작업에는 실패하는 증거가 있어야 교체를 완료한다.

### T-06 게시 시점을 이벤트 위치로 지정

위치: [test_agent.py](../../services/agent/tests/test_agent.py),
`test_publication_fence_invalidates_already_sent_results` (372행), 특히 378행의 `anext` 3회.

지금은 세 번째 이벤트가 `answer.started`라 검사 의도와 일치한다. 다만 읽는 사람은 세 번의 순회가
어떤 상태를 만드는지 다른 코드를 확인해야 한다. 현재의 6개 정상 이벤트 순서는 문서화된 동작이므로
위치 사용 자체를 회귀 결함으로 판정하지 않는다.

관련 코드를 손볼 때 `answer.started`를 명시적으로 확인한 뒤 철회·취소를 발생시키도록 개선할 수 있다.
이벤트 종류까지 소비하는 방식이면 횟수나 시간을 제한하고, 정상 이벤트 순서는 별도 계약 검사로 유지한다.
무효화 후 answer.delta 금지·단일 terminal 검사를 줄이지 않는다.

## 유지해야 할 유사 검사

| 비슷해 보이는 대상 | 유지 근거 |
|---|---|
| `test_agent.py`의 기본 ID 정규식과 `test_cli.py`의 같은 정규식 | [서버 실행 ID](../../services/agent/README.md#서버-실행-id)에 `run-` + UUID hex가 명시되어 있다. 코어 생성과 실제 CLI 출력이라는 별도 경계를 확인한다. 최초 조사 중 떠올린 축소 후보에서 제외했다. |
| RunRequest 거부와 HTTP 입력 거부 | 전자는 schema, 후자는 헤더·실행 등록·공급자 호출 전에 422로 종료하는 연결 동작을 확인한다. |
| 근거 오류 검사와 `test_unsuitable_read_results_never_call_model` | 오류 결과뿐 아니라 잘못된 근거를 모델에 보내지 않는 추가 속성을 확인한다. |
| 코어 취소, HTTP disconnect, AnyIO 반복 취소, 실제 Uvicorn 종료 | 취소의 시작점과 정리 책임이 다르다. 실제 서버의 종료 순서는 모의 lifespan 호출만으로 검증되지 않는다. |
| 일반 공급자 대기와 취소를 무시하는 공급자 대기 | 즉시 정리와 제한된 정리 대기·늦은 반환·예외 회수는 다른 동작이다. [과거 결함 재주입 기록](../../services/agent/README.md#로컬-검증-기록)도 있다. |
| 종료 기록의 필드 허용 목록과 `_client.is_closed` | 정보 비보관·자원 해제라는 직접 관찰하기 어려운 요구를 보호한다. 대체 증거 없이 제거하지 않는다. |
| `gateway.inputs == []`, 권한 거부 시 호출 0회, 재시도 없는 요청 1회 | 구현 취향이 아니라 전송 금지·호출 예산·재시도 정책의 관찰값이다. |

## 적용 순서와 완료 조건

1. T-01~03은 작은 테스트 변경으로 적용할 수 있다. 입력 경로와 보호할 단정을 유지하고 해당 파일을 실행한다.
2. T-04는 도우미 변경이 여러 HTTP 검사에 영향을 주므로 별도로 적용한다. 기존 HTTP·수명 검사와 동일 바이트 분할·결합 재현을 함께 확인한다. 실제 서버 검사를 대체하지 않는다.
3. T-05~06은 지금 강제로 추상화하지 않고 관련 구조를 변경할 때 판단한다.

최초 점검에서는 테스트를 변경하지 않았다. T-01은 두 함수 본문을 합치되 두 입력 사례를 유지하며,
나머지도 검증을 없애는 대신 단정을 교체하는 방향으로 정했다. 실제 적용 결과는 다음과 같다.

## 적용 결과와 검증

2026-10-15 후속 요청으로 T-01~04를 로컬 작업 사본에 적용했다. 제품 코드와 T-05~06은 변경하지 않았다.

| 항목 | 적용 내용 | 보존한 검증 |
|---|---|---|
| T-01 | `test_precancelled_run_makes_no_calls_and_preserves_server_id`에 ID 생략/명시 사례 통합 | 조회 0회, 단일 취소 이벤트, 순번·wire 검사, 명시 ID 보존 |
| T-02 | 수정 전 locator의 복사본을 기준으로 재조회 결과 비교 | 소비자의 변경 격리, 빈 evidence, 빈 결과의 별도 bundle ID. CLI의 독립 발췌 정답도 유지 |
| T-03 | 내부 dict 순서 대신 `finished_count`와 `request_cancel` 결과 검사 | 오래된 완료 ID 거부, 남은 완료 ID 유지, 활성 실행 유지. 개인정보 비보관 검사는 그대로 유지 |
| T-04 | body bytes를 누적하고 완성된 프레임만 decode·게시 | 프레임 완성 즉시 관찰, UTF-8 분할, ID·종류·JSON 검증, 정상 종료 시 미완성 프레임 거부 |

[새 도우미 회귀 검사](../../services/agent/tests/test_http_helpers.py)는 두 함수·7개 사례다.
이벤트별 청크·전체 결합·바이트별 분할의 3개 정상 사례와 ID 불일치·종류 불일치·깨진 JSON·미완성 프레임의 4개 실패 사례를 검사한다.
완성된 이벤트가 응답 종료 전 queue에 나타나는지도 확인한다. 전송 중 취소·지연·disconnect는 기존 HTTP 수명 검사가 계속 담당한다.

### 정상 코드 실행

기존 backend 가상환경의 Python 3.14.7, pytest 8.4.2, Pydantic 2.13.4를 사용했다.
현재 작업 사본의 Agent `src`·테스트를 아래 명령으로 실행했다. 제한 환경의 pytest가 출력 없이 멈춰 중단했고,
일반 Windows 사용자 컨텍스트에서 최종 실행했다.

```powershell
python -B -m pytest -c services/agent/pyproject.toml services/agent/tests -p no:cacheprovider --durations=5
python -B -m ruff check services/agent
python -B scripts/check_docs.py --orphans
git diff --check
```

- **전체 Agent 228개 통과, 최종 실행 4.86초.** CLI subprocess와 실제 loopback Uvicorn 종료 4개 사례를 포함한다.
- 최초 221개 사례는 T-01 통합 이후에도 유지된다. 새 도우미 회귀 7개를 더해 228개가 되었다. 함수 수는 82 → 83, 테스트 파일은 9 → 10이다.
- Agent lint와 diff 공백 검사를 통과했다. 문서 링크·앵커 검사 34개 문서에서 오류 0개다. 도달성 출력의 기존 `AGENTS.md`는 변경하지 않았다.

### 결함을 다시 넣었을 때의 검출

합성 Agent 패키지를 별도 디렉터리에 복사하고 각 결함을 하나씩 넣었다. 각 복사본의 `src`를 지정해 관련 테스트만 실행했다.
실패가 수집 오류나 환경 오류 때문인지 로그를 대조했으며 제품 소스에는 결함을 남기지 않았다.

| 주입한 결함 | 실행한 검사 | 관찰한 실패 |
|---|---|---|
| 시작 이벤트 전 취소 확인 제거 | T-01 통합 검사 두 입력 | 2개 실패: `run.cancelled` 앞에 `run.started`가 추가됨 |
| 명시한 서버 ID를 무시하고 자동 생성 | T-01 통합 검사 두 입력 | 명시 ID 사례 1개 실패, 생략 사례 통과 |
| 조회 결과의 `deepcopy` 제거 | T-02 복사 격리 검사 | 1개 실패: 재조회 locator가 원래 값과 다름 |
| 가장 오래된 기록 대신 최신 기록 제거 | T-03 상한 검사 | 1개 실패: 제거되어야 할 ID에 대한 거부가 발생하지 않음 |
| 상한 초과 시 완료 기록 전체 제거 | T-03 상한 검사 | 1개 실패: 완료 기록 수가 2가 아닌 0 |
| 상한 초과 시 활성 기록도 제거 | T-03 상한 검사 | 1개 실패: 활성 실행 수가 1이 아닌 0 |
| SSE 도우미를 수정 전 코드로 복원 | 새 도우미 검사 7개 | 결합·바이트별 분할 2개 실패, 나머지 5개 통과 |

복사 격리의 첫 재현에서는 빈 질문 조회가 공유 evidence를 비워 `IndexError`로 실패했다.
오염을 정확한 단정에서 드러내도록 locator 비교를 빈 질문 조회보다 앞으로 옮겼고,
최종 suite와 해당 결함만 다시 실행해 locator 불일치로 실패함을 확인했다.

이 결과는 변경한 검사의 보호 동작과 관련 회귀에 대한 로컬 근거다. 전체 가능한 결함에 대한 완전성,
실제 검색·답변 품질, 배포 환경, 원격 CI 통과를 의미하지 않는다.
