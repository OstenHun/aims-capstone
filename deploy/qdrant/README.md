# 클러스터 내부 Notion 문서 검색

제품 서버는 기존 학회원 인증 게이트웨이 뒤에서 서비스합니다. 수집기는 Notion을 읽기 전용으로 사용하며, 두 예약 작업이 같은 영속 볼륨을 사용합니다. 아래 설정의 서비스 주소·컬렉션·모델은 배포할 환경에서 확인합니다.

## 필요한 설정

같은 Kubernetes 네임스페이스에 아래 이름으로 설정을 준비합니다. 민감한 값을 이미지나 Git에 넣지 않습니다.

| 설정 객체 | 키 및 용도 |
| --- | --- |
| ConfigMap `aims-search` | `QDRANT_URL` 클러스터 내부 서비스 주소, `QDRANT_COLLECTION` 전용 컬렉션 이름, `AIMS_EMBEDDING_URL` 승인된 임베딩 서비스의 전체 요청 주소(예: /v1/embeddings), `AIMS_EMBEDDING_MODEL`, `AIMS_EMBEDDING_DIMENSIONS`, `AIMS_PUBLIC_ORIGIN` 제품 공개 주소. 이름 있는 벡터라면 `QDRANT_VECTOR_NAME`, 검색 점수 하한을 정했다면 `AIMS_QDRANT_MIN_SCORE`를 지정합니다. |
| ConfigMap `aims-notion-source` | `NOTION_DATA_SOURCE_ID`, `NOTION_PROJECT_NAME`, 선택 키 `NOTION_PAGE_SCOPE`. 확인한 공유 소스는 `<Notion 데이터 소스 ID>`, 프로젝트 값은 `AIMS(Aolda Intelligence Management System)`입니다. 데이터 소스 전체를 수집하려면 `NOTION_PAGE_SCOPE`를 `all`로 지정합니다. 이미 실행한 환경에서 범위를 바꿀 때는 두 예약 작업이 함께 새 수집 상태 파일로 시작해야 하며, 공개 조건은 [수집기 안내](../../services/ingestion/README.md)를 따릅니다. |
| Secret `aims-notion-reader` | `NOTION_TOKEN`에 대상 데이터 소스를 읽을 수 있는 연결 토큰을 설정합니다. |
| Secret `aims-qdrant-reader`, `aims-qdrant-writer` | 각각 `QDRANT_API_KEY`. 질문 서버와 수집기에 서로 다른 컬렉션 권한을 부여합니다. |
| Secret `aims-embedding` | 임베딩 제공자가 요구하는 경우 `AIMS_EMBEDDING_API_KEY`. 인증이 필요 없는 내부 제공자에서는 빈 Secret을 사용합니다. |
| Secret `aims-member-gateway` | `AIMS_MEMBER_GATEWAY_KEY`. 인증 게이트웨이와 질문 서버만 아는 충분히 긴 무작위 키를 사용합니다. |
| Secret `aims-qdrant-keywords-reader`, `aims-qdrant-keywords-writer` (선택) | 각각 `QDRANT_KEYWORD_COLLECTION`과 그 컬렉션만 읽는(질문 서버)·쓰는(수집기) `QDRANT_KEYWORD_API_KEY`. 아래 [키워드 보조 컬렉션](#키워드-보조-컬렉션)을 준비한 뒤 둘을 함께 만듭니다. |

서버는 클러스터 내부 Service로 제공됩니다. 학회원 인증 게이트웨이가 요청마다 외부에서 받은 `X-Aims-Member-Id`·`X-Aims-Gateway-Key`를 제거하고 로그인한 회원의 고유 식별자와 공유 키로 덮어씁니다. 전달 경로를 내부 신뢰 구간으로 제한하고, 전송 구간에는 사용 중인 TLS 정책을 적용합니다. 브라우저에 공유 키를 전달하지 않습니다. 대화 경로는 단일 서버 메모리이므로 서버 교체 시 새 대화로 시작합니다.

운영 환경의 기존 전용 컬렉션이 Cosine 거리와 지정된 벡터 이름·차원 수를 제공하는지 확인합니다. 자료 적재와 질문 양쪽에 같은 모델과 버전을 사용합니다. 관리자가 scope, model, kind, page_id, revision, source, audience에 keyword 형식의 인덱스를, guidance에 bool 인덱스를 준비합니다. guidance는 모든 검색이 거르는 필드라, 인덱스가 없으면 검색 후보마다 디스크의 payload를 읽습니다(11-24 Qdrant 캐시가 비었을 때 검색 한 번이 6~10초). 엄격한 필터 모드가 아니어도 필요합니다. 인덱스가 없으면 Qdrant가 지도용 문서 정보(`kind=page`)를 찾으려고 본문 조각까지 모든 점의 payload를 읽습니다. `on_disk_payload` 컬렉션에서는 캐시가 비어 있을 때 목록 조회 한 번이 질문 서버의 8초 제한을 넘을 수 있습니다(테스트 클러스터 11-24, 점 5만여 개에서 7.5초). 인덱스를 만든 뒤에는 0.1초 안팎입니다. `audience`는 질문 서버가 부원별 열람 범위를 거를 때 씁니다. `source`는 전체 대조가 자기 데이터 소스의 문서만 고를 때 씁니다. Qdrant를 재설치하거나 컬렉션을 자동 생성하지 않습니다. 기존 다른 형식의 벡터 데이터가 있다면 이 제품의 [원문 구간 계약](../../contracts/source/notion-search.md)을 만족하는 데이터부터 수집합니다. 빈 후보와 백엔드 오류는 서로 다른 결과입니다. 점수 하한을 생략하면 관련성이 낮은 질문에도 가장 가까운 문서가 나타날 수 있습니다. 운영 투입 전에 실제 한국어 질문과 정답 원문으로 하한을 보정합니다.

질문 서버의 지도는 조직 → 활동 공간 → 프로젝트 → 문서 순서다. 어느 활동 공간이 어느 Notion 데이터 소스를 가지는지는 `services/agent/src/aims_agent/policy/organization.json`이 정한다. 다른 파일을 쓰려면 `AIMS_ORGANIZATION`에 경로를 준다. 데이터 소스를 새로 연결하면 이 파일의 해당 활동 공간 `sources`에 ID를 넣는다. 데이터 소스가 없는 이전 문서는 `unlabelled_board`에 놓인다. 지도 제목 검색은 서버가 문서 정보를 읽어 직접 거르므로 `title` 인덱스가 필요 없다.

이전 버전 안내: 지도 제목 검색에 `title` 인덱스를 만든 경우 `{"type":"text","tokenizer":"prefix","min_token_len":1,"max_token_len":100,"lowercase":true}`를 사용합니다. 이렇게 하면 `예시문`으로 `예시문서 보관 안내`를 찾을 수 있습니다. 현재 버전은 이 인덱스를 쓰지 않습니다.

## 키워드 보조 컬렉션

뜻 검색(임베딩)은 "스토리지"처럼 짧은 제목 블록에 끌리고, 질문에 없는 고유명사("Ceph")가 적힌 문서를 놓친다. 키워드 검색을 더하면 정답 문서가 후보에 오르는 질문이 16개 중 10개에서 12개로 늘었다(11-24 오프라인 비교). Qdrant 1.16은 이미 있는 컬렉션에 벡터를 더할 수 없어서, 키워드 벡터는 옆 컬렉션에 같은 점 ID로 둔다. 본 컬렉션이 정본이다. 키워드로 찾은 점도 본 컬렉션의 조각과 문서 정보로 다시 읽어 revision·열람 범위를 확인한다. 규칙은 [계약](../../contracts/source/notion-search.md#키워드-검색)에 있다.

1. **만들기:** 관리자 키로 `PUT /collections/<이름>`에 `{"vectors": {}, "sparse_vectors": {"keywords": {"modifier": "idf"}}}`를 보낸다. scope, model, kind, page_id, revision, audience에 keyword 인덱스를, guidance에 bool 인덱스를 만든다.
2. **키:** 본 컬렉션 키처럼 JWT로 그 컬렉션만 읽는 키와 읽고 쓰는 키를 서명한다. Secret `aims-qdrant-keywords-reader`(질문 서버), `aims-qdrant-keywords-writer`(두 예약 수집 작업)에 `QDRANT_KEYWORD_COLLECTION`과 `QDRANT_KEYWORD_API_KEY`를 넣는다. 매니페스트는 두 Secret을 `optional`로 읽는다.
3. **채우기:** 수집 예약 작업과 같은 설정·상태 볼륨으로 `python -m aims_ingestion backfill-keywords`를 한 번 돌린다(writer Secret, `aims-search`, `aims-qdrant-writer`, 원본 설정과 `/state` 볼륨). 수집 작업의 잠금을 잡고 돌기 때문에 그동안 수집은 기다리거나 건너뛴다. Notion과 임베딩을 부르지 않고 본 컬렉션의 현재 revision 조각만 읽는다. 끝에 현재 revision이 아닌 키워드 점을 지운다. 다시 돌리면 빠지거나 바뀐 점만 쓴다. 이후에는 수집이 게시할 때마다 같이 쓴다. 제목이 바뀌면 그 문서의 키워드 점만 다시 쓴다. 테스트 클러스터(Qdrant 메모리 1Gi)에서는 backfill이 본문 payload를 모두 읽어 캐시를 비웠고, 직후 검색 한 번이 6~10초로 늘었다가 몇 분 안에 1초로 돌아왔다. 질문 서버를 바꾸기 전에 검색 시간이 돌아왔는지 확인한다.
4. **켜기:** reader Secret이 있는 상태로 질문 서버를 다시 시작한다. 기동 검사가 `keywords` 희소 벡터와 IDF 설정을 확인한다.
5. **끄기:** 질문 서버에서 reader Secret을 빼고 다시 시작하면 뜻 검색만 쓴다. 키워드 컬렉션은 지우지 않아도 된다.

## 부원별 열람 범위

질문 서버가 답 문장을 쓰게 하려면 `AIMS_MEMBER_ANSWER_POLICY`(승인 파일 경로, `purpose: member-document-answers-v1`)와 `AIMS_GENERATION_BASE_URL`·`AIMS_GENERATION_MODEL`·`AIMS_GENERATION_CA_FILE`·`AOLDA_AIMS_API_KEY`를 준다. 테스트 클러스터에서는 일반 대화 Pod처럼 `127.0.0.1:443`에서 TLS를 받아 LiteLLM `/v1/chat/completions`만 넘기는 nginx 사이드카를 둔다. 지정하지 않으면 이전처럼 가장 가까운 발췌 하나를 그대로 답한다. LiteLLM은 `store_prompts_in_spend_logs: true`라 보낸 발췌가 사용 기록 DB에 남는다(보존 기간 설정 없음, 2026-11-23 확인). 임베딩도 같은 게이트웨이로 본문을 보내므로 새로 생긴 경로는 아니지만, 열람 범위가 좁은 원본을 연결하기 전에 LiteLLM 운영 쪽과 보존 설정을 정한다.

수집기는 데이터 소스마다 `AIMS_SOURCE_AUDIENCE`(기본 `aolda-members`)를 모든 문서와 본문 조각의 `audience`로 저장한다. 질문 서버는 `AIMS_MEMBER_ROSTER`가 가리키는 명부 JSON으로 게이트웨이가 넘긴 부원 식별자를 묶음 목록으로 바꾼다. 명부가 없으면 모든 부원이 `aolda-members`다.

```json
{"default": ["aolda-members"], "members": {"lead-demo": ["aolda-members", "aolda-leads"]}}
```

명부에 없는 부원은 `default` 묶음을 받는다. 명부는 ConfigMap으로 마운트하고, 바꾸면 질문 서버를 다시 시작한다.

**배포 순서.** `audience`가 없는 기존 기록은 새 질문 서버에서 아무에게도 보이지 않고, 이전 질문 서버는 `audience`를 검사하지 않는다. 그래서 아래 순서를 지킨다.

1. 수집기를 새 이미지로 바꾸되 모든 데이터 소스의 `AIMS_SOURCE_AUDIENCE`를 기본값(`aolda-members`, 전원)으로 둔다. 전체 대조를 한 번 끝내 모든 문서에 `audience`를 채운다. 이 단계에서는 제한된 문서가 없으므로 이전 질문 서버가 그대로 서비스해도 된다.
2. 질문 서버를 새 이미지로 바꾼다.
3. 그 뒤에만 특정 묶음으로 제한할 데이터 소스의 `AIMS_SOURCE_AUDIENCE`를 바꾸고 전체 대조를 돌린다. 이전 질문 서버가 남아 있는 동안 제한 문서를 수집하면 그 서버가 제한을 무시한다.

질문 서버는 문서 정보를 캐시하지 않고 요청마다 읽으므로, 전체 대조가 묶음을 줄이면 다음 요청부터 바로 적용된다.

**시연에서 차이 보이기.** 테스트 클러스터에서는 로그인 대신 질문 서버 앞 프록시나 호출 스크립트가 `X-Aims-Member-Id`를 정한다. 명부에 묶음이 다른 식별자 둘(예: `member-demo`는 기본 묶음, `lead-demo`는 `aolda-leads` 추가)을 두고, 한 데이터 소스의 `AIMS_SOURCE_AUDIENCE`를 `aolda-leads`로 수집하면 두 식별자의 지도·검색 결과가 달라진다. 지금 수집하는 데이터 소스는 하나라서, 같은 문서 묶음으로는 두 식별자의 결과가 같다.

## 프로젝트 6개 항목 노드

조직 설정에서 `"facets": true`인 활동 공간(지금은 개발팀 프로젝트 보드)의 프로젝트는 지도에서 열면 배경과 목표 / 기술과 선택 이유 / 구조와 주요 기능 / 현재 상태와 운영 / 결과와 배운 점 / 앞으로의 방향 6칸이 같은 순서로 펼쳐진다. 문서 목록은 "문서 N건 · 날짜순" 노드로 접혀 있고 누르면(`expand=docs:<프로젝트>`) 6칸 아래로 날짜순 목록이 펼쳐진다. 인프라 이슈·디자인 보드는 전처럼 문서 목록으로 열린다.

칸의 내용은 `aims-project-nodes` CronJob(`project-nodes.yaml`, 매주 일요일 05:00 KST)이 만든다.

- 칸마다 그 프로젝트 문서만 뜻 검색(v1)으로 16개 후보를 찾고 앞뒤 블록을 붙여 근거 묶음 최대 6개를 고른다. 최종 블로깅의 `활동회고`·`활동 진행과정`·`초기 기획서` 같은 템플릿 절을 칸에 맞게 먼저 쓴다.
- 모델은 요약 1~2문장과 세부 항목 최대 3개를 쓰고, 문장마다 결과·계획·제안 중 하나와 근거 발췌에서 그대로 옮긴 구절을 붙인다. 서버가 구절이 실제 발췌에 있는지 검사하고 통과한 문장만 저장한다. 근거가 없거나 모델이 근거 부족으로 답하면 "기록 없음"이다.
- 근거로 쓴 문서 revision 묶음이 지난주와 같고 신고가 없으면 모델을 부르지 않는다. 지도에는 칸마다 만든 날(`기준 YYYY-MM-DD`)이 붙는다.
- 노드는 같은 컬렉션에 `kind=project_node` 점(벡터 없음)으로 열람 묶음마다 하나씩 저장한다. 그 묶음이 읽을 수 있는 문서만 근거로 쓴다. 만든 뒤 근거로 읽은 문서 중 하나라도 그 묶음이 더는 읽을 수 없게 되면 지도는 그 칸 전체를 "다음 갱신에서 다시 만듭니다"로 가린다(세부 항목 이름도 그 문서에서 왔을 수 있다). 모델이 쓰는 동안 문서가 바뀌거나 다른 프로젝트로 옮겨지면 저장하지 않고 지난주 노드를 둔다. 엄격한 필터 모드라면 `project` keyword 인덱스를 더한다.
- 부원은 칸이나 세부 항목을 골라 "틀린 내용 신고"를 누를 수 있다. 신고는 별도 컬렉션(`AIMS_REPORTS_COLLECTION`)에 노드 버전마다 한 건으로 저장된다. 질문 서버에는 그 컬렉션만 쓸 수 있는 키(`AIMS_REPORTS_QDRANT_API_KEY`)를 준다. 신고는 부원이 본 버전(노드 ID 끝 8자리)을 함께 보내고, 그사이 새 버전이 나왔으면 409로 거절한다. 신고된 칸은 "신고됨"으로 표시되고 다음 주간 실행에서 원문이 그대로여도 다시 만든다. 다시 만든 뒤 같은 근거로 또 신고되면 "기록 없음"으로 내리고 Job 로그에 `needs_review` 줄을 남긴다. 근거 문서가 바뀌면 신고 여부와 관계없이 새 근거로 다시 만든다.
- 필요한 설정: ConfigMap `aims-project-nodes`(`AIMS_GENERATION_BASE_URL`, `AIMS_GENERATION_MODEL`, 선택 `AIMS_GENERATION_CA_FILE`·`AIMS_GENERATION_MAX_OUTPUT_TOKENS`, `AIMS_REPORTS_COLLECTION`, 승인 파일 `policy.json` = `{"purpose": "project-node-summaries-v1", "base_url": …, "model": …}`. Job이 `/etc/aims-project-nodes/policy.json`으로 마운트한다), Secret `aims-qdrant-node-builder`(`QDRANT_API_KEY`: 문서 컬렉션 쓰기 + 신고 컬렉션 읽기), Secret `aims-qdrant-reports-writer`(`AIMS_REPORTS_COLLECTION`과 신고 컬렉션만 쓰는 `QDRANT_API_KEY`. 질문 서버가 둘을 함께 읽고, 없으면 신고를 받지 않는다). 신고 컬렉션은 벡터 없이 만들고 `scope`·`kind`·`project` keyword 인덱스를 둔다. 테스트 클러스터는 질문 서버처럼 TLS 중계 사이드카를 Job의 네이티브 사이드카로 둔다.
- 프로젝트는 `AIMS_PROJECT_NODE_PARALLEL`개(기본 3, 1~8)씩 동시에 만든다. 한 프로젝트의 6칸은 앞 칸이 읽고 쓴 것을 뒤 칸이 피해야 하므로 차례로 만든다. 모델 게이트웨이(Pod 1개)의 시간 초과가 늘면 값을 낮춘다.
- 한 프로젝트만 먼저 만들어 보려면 `python -m aims_agent.project_nodes --project "<프로젝트 이름>"`을 같은 설정으로 실행한다.
- 한계: 요약이 인용 구절의 뜻을 뒤집는 경우는 검사로 막지 못한다(신고로 고친다). 열려 있는 지도는 문서 목록이 바뀔 때만 자동으로 다시 읽으므로, 신고·주간 갱신으로 바뀐 칸은 프로젝트를 다시 열어야 보인다. 노드는 주 1회만 바뀌므로 그 사이 문서가 바뀌어도 다음 일요일까지 이전 요약이 남는다. 이름이 바뀐 프로젝트의 이전 노드는 지도에서 읽히지 않을 뿐 지우지 않는다. 키워드 검색은 아직 쓰지 않는다(`Builder.facet`의 검색 한 곳에 끼울 수 있다).

## 다른 팀스페이스 원본 추가

열람 권한은 팀스페이스 단위로 나뉜다(2026-11-23 확정). 그래서 수집 원본(팀스페이스의 데이터 소스) 하나에 대상 묶음 하나를 두고, 페이지별 묶음은 두지 않는다. Leads·운영지원 같은 팀스페이스의 데이터 소스를 더할 때는 아래 순서를 따른다.

1. **통합 초대.** 그 팀스페이스에서 수집할 데이터베이스 페이지에 수집용 Notion 통합을 초대한다. 통합에 공유된 행은 모두 수집되므로, 그 묶음에 보여도 되는 데이터베이스만 초대한다.
2. **묶음 이름 정하기.** 팀스페이스마다 소문자 이름을 하나 정한다(예: `aolda-leads`, `aolda-ops`). 질문 서버 명부(`AIMS_MEMBER_ROSTER`)에서 그 팀스페이스를 볼 수 있는 부원에게 이 묶음을 더한다. 명부를 먼저 배포하고 질문 서버를 다시 시작한다.
3. **수집 목록에 더하기.** ConfigMap `aims-notion-source`의 `AIMS_NOTION_SOURCES`(JSON 목록)에 `{"id": <데이터 소스 ID>, "state": "/state/<이름>.sqlite", "audience": <묶음 이름>}`을 더한다. 묶음을 프로젝트로 나눌 속성이 `프로젝트명`이 아니면 `project_property`, 기록일자 속성이 `기록일자`가 아니면 `recorded_property`를 함께 준다(선택·다중 선택 속성의 첫 값, 날짜·생성 시각 속성을 읽는다). 기존 CronJob 한 쌍이 목록을 차례로 수집하고, 원본이 둘 이상이면 상태 볼륨의 `sources.lock`으로 증분·전체 작업이 번갈아 돌아 원본 사이로 옮긴 페이지를 서로 지우지 않는다. 상태 파일은 원본마다 따로 둔다.
4. **지도 연결.** 질문 서버의 `policy/organization.json`(또는 `AIMS_ORGANIZATION` 파일)에서 해당 활동 공간의 `sources`에 데이터 소스 ID를 넣는다. 프로젝트 속성이 없는 원본은 `ungrouped`로 묶음 이름을 준다(기본 "프로젝트 미지정"). 넣지 않은 원본의 문서는 `unlabelled_board` 아래에 보인다.
5. **첫 전체 대조.** 전체 대조를 한 번 돌리고, 명부에 묶음이 있는 식별자와 없는 식별자로 지도·검색 결과가 다른지 확인한다.

동아리 배포에서는 활동 공간 세 곳의 데이터 소스를 연결했다. 공개본의 `organization.json`과 테스트에는 가짜 ID를 넣었다.

## 이미지 받기 (GHCR)

(공개본에는 이 워크플로를 넣지 않았다.) 원본 저장소에서는 `main`에 병합되면 `.github/workflows/publish-image.yml`이 이미지를 빌드해 `ghcr.io/aolda/aims-knowledge:<커밋 전체 SHA>`로 올린다(빌드가 순서대로 끝나지 않을 수 있어 `:main` 같은 움직이는 태그는 두지 않는다). 올릴 때는 Actions의 `GITHUB_TOKEN`(`packages: write`)만 쓴다. 패키지는 비공개라 클러스터가 받으려면 `aims` 네임스페이스에 읽기 전용(`read:packages`) 토큰으로 만든 `imagePullSecret`이 필요하다. 토큰은 사람이 직접 만들어 등록하고 채팅·메신저에 붙이지 않는다. 등록한 뒤 Deployment·CronJob의 이미지를 `ghcr.io/aolda/aims-knowledge:<커밋>`으로 바꾸고 `imagePullSecrets`를 더하면, 노드마다 이미지를 따로 옮기거나 Pod를 한 노드에 묶지 않아도 된다.

## 빌드 및 검증

저장소 루트에서 이미지를 빌드합니다.

```sh
docker build -f deploy/qdrant/Dockerfile -t aims-knowledge:local .
kubectl kustomize deploy/qdrant
```

이미지는 기본으로 `http,llm` 추가 의존성을 넣습니다. 질문 서버의 부원 답변 생성과 일반 대화가 모두 모델 게이트웨이 클라이언트(`httpx2`)를 씁니다. 일반 대화 실행과 서버 환경변수는 [Agent 실행 안내](../../services/agent/README.md#로컬-일반-대화)를 따릅니다.

환경별 Kustomize 설정에서 이미지 이름·태그를 클러스터가 가져올 검증된 이미지로 교체하고 네임스페이스와 저장소 클래스를 지정합니다. 예약 작업은 한국시간 5분 간격과 매일 03시에 실행합니다. 최초 증분 작업도 전체 적재를 수행합니다. 즉시 시작하려면 배포 후 해당 네임스페이스에서 아래처럼 예약 작업으로부터 일회성 작업을 만들 수 있습니다.

```sh
kubectl create job --from=cronjob/aims-sync-full aims-sync-initial
kubectl logs -f job/aims-sync-initial
```

성공 기록에서 처리·철회·실패 건수와 마지막 성공 시각을 확인합니다. 전체 목록을 끝까지 읽지 못한 실행은 누락 문서를 일괄 철회하지 않습니다. 적재 후에는 학회원으로 접속해 지도에 게시된 문서 제목이 보이는지, 첫 질문의 발췌와 연결된 지도 문서가 일치하는지, 같은 대화의 후속 질문이 동작하는지 검증합니다. 별도의 시험용 데이터 소스에서 작성 중·완료·수정·완료 취소·삭제를 확인하고, 다른 회원이 해당 대화를 열거나 취소할 수 없는지도 확인합니다. 작업 실패 시 예약 작업 로그와 마지막 성공 지점을 확인하고 재실행합니다. 5분은 실행 주기이며 반영 시간의 상한은 아닙니다.
