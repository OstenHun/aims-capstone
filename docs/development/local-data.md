# 개인 로컬 데이터

> 요약: 실제 발췌 팩은 Git 밖에 두고 절대 경로를 명시해 로컬 PoC에서만 읽습니다. 합성 실행에는 필요하지 않으며 파일 로딩은 live Notion 연동이나 원문 승인·운영 ACL을 뜻하지 않습니다.

## 주제 색인

- [설정](#설정) · [보존하는 경계](#보존하는-경계) · [시험](#시험)

## 설정

기본 자료는 저장소의 합성 fixture입니다. `AIMS_LOCAL_DATASETS=1`은 로컬 자료 API를 켭니다.
실제 팩을 사용할 경우 backend 프로세스에 `AIMS_LOCAL_DATASET_PATH`를 허용된 JSON 파일의
절대 경로로 설정합니다. 개인 허브 탐색이나 자동 fallback은 없습니다.

```powershell
$env:AIMS_LOCAL_DATASETS = "1"
$env:AIMS_LOCAL_DATASET_PATH = "C:\private-data\amdb-infra-v1.json"
```

예시 경로는 사용자가 승인한 실제 위치로 바꿉니다. 파일 자체를 저장소에 복사하지 않습니다.
설정 후 앱에서 실제 자료 모드를 직접 선택합니다. 설정이 없거나 파일·버전·검증이 맞지 않으면
실제 자료를 제공하지 않습니다. HTTP·검증 동작의 상세는 [backend 경계](../../prototype/aims-graph-view-agent/backend/README.md#local-dataset-boundary)에 있습니다.

## 보존하는 경계

loopback 서버·frontend same-origin proxy·no-store·dataset ID/세대·파일 해시·출처 버전과
원문 상태 제한을 유지합니다. 로컬 guard는 운영 인증이나 사용자별 ACL의 대체가 아닙니다.
허용된 발췌 파일만 읽으며 평가 정답·금지 주장 등은 런타임 projection에서 제외합니다.
코드는 JSON 파일 옆의 Python 스크립트를 실행하지 않습니다.

과거 팩의 `runtime_loading=manual_only_not_connected`는 캡처 시점의 메타데이터로
검증·해시와 함께 보존합니다. 현재 앱은 명시적으로 설정한 로컬 파일을 읽을 수 있으며
live Notion 조회·전체 수집·LLM 전송은 구현하지 않았습니다.

## 시험

기본 backend 테스트는 직접 작성한 합성 입력으로 실제 자료 형식의 검증도 수행합니다.
`synthetic_only=false`는 해당 validator 입력 형식을 검증하기 위한 시험 값일 뿐
실제 원문을 포함한다는 뜻이 아닙니다. 기존의 합성 fixture는 `synthetic_only=true` 그대로입니다.

실제 팩 검사는 [integration 검사](../../tests/README.md#integration)에 따라
`AIMS_RUN_PRIVATE_DATA_TESTS=1`과 절대 경로를 함께 설정한 경우에만 수행합니다.
기본 검사 통과를 위해 실제 자료 관련 부정 테스트를 모두 skip하지 않습니다.
