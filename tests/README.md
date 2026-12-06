# 구성요소 간 테스트

> 요약: 최상위 tests는 계약·통합 검사를 위한 공간입니다. 일반 검사는 컴포넌트 옆에 두고 개인자료 검사는 명시적 opt-in으로 분리합니다. 테스트 추가·축소는 연결된 공통 기준을 따릅니다.

## 주제 색인

- [Contract](#contract) · [Integration](#integration) · [컴포넌트 검사](#컴포넌트-검사)

## Contract

`tests/contract/`는 공통 계약의 소비자와 구현이 생길 때 추가합니다.
현재 PoC 계약 일치는 [backend 검사](../prototype/aims-graph-view-agent/backend/tests/test_exported_contract.py)가 맡습니다.
테스트가 없는 빈 placeholder를 통과한 검사로 세지 않습니다.

## Integration

`tests/integration/`에는 제품의 Notion 검색·배포 통합 검사([Notion·Qdrant](integration/test_notion_qdrant.py), [키워드 보조 컬렉션](integration/test_keyword_search.py), [배포 설정](integration/test_qdrant_deploy.py))가 있고 제품 검사 CI가 돌립니다.

PoC 자료 형식을 쓰는 실제 개인자료 검사는 PoC backend 테스트 옆([test_private_dataset.py](../prototype/aims-graph-view-agent/backend/tests/test_private_dataset.py))에 두며 기본 실행에서는 건너뜁니다. [PoC 개발 환경](../docs/development/README.md#합성-poc-실행)을 설치한 뒤
저장소 루트에서 아래 명령을 실행합니다(PoC backend 폴더로 이동해 실행). 예시 경로는 Git 밖의 허용된 실제 파일로 바꿉니다.

```powershell
$env:AIMS_RUN_PRIVATE_DATA_TESTS = "1"
$env:AIMS_LOCAL_DATASET_PATH = "C:\private-data\reference-pack.json"
Set-Location prototype\aims-graph-view-agent\backend
.\.venv\Scripts\python.exe -m pytest tests/test_private_dataset.py
Remove-Item Env:AIMS_RUN_PRIVATE_DATA_TESTS
Remove-Item Env:AIMS_LOCAL_DATASET_PATH
```

opt-in 플래그가 없으면 이 개인자료 검사만 skip하며, opt-in 후 경로 누락이나 잘못된 자료는 실패합니다.
기본 backend 테스트의 변조·참조·해시·정책 검사는 작성된 합성 입력으로 계속 실행합니다.
실제 문서 본문은 검사 로그에 출력하지 않습니다. [자료 설정과 제한](../docs/development/local-data.md)을 함께 확인합니다.

## 컴포넌트 검사

[테스트 추가·유지·축소 기준](../docs/development/testing-policy.md)에서 중복·구현 결합 판단과 변경 후 실행 범위를 확인합니다.

[기본 검증 명령](../docs/development/README.md#검증) · [backend](../prototype/aims-graph-view-agent/backend/README.md) ·
[frontend](../prototype/aims-graph-view-agent/frontend/README.md) · [문서 도구](../scripts/README.md)
