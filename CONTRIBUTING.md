# 공동 개발과 리뷰

> 요약: 짧은 작업 브랜치와 PR로 변경을 전달하고 작성자의 자체 검토와 CI 뒤 main에 합칩니다. 상대방 승인은 병합 조건이 아닙니다. 브랜치·병합·검증·데이터 관리 규칙은 이 문서, 실행 명령은 개발 안내, 구현 담당은 아키텍처 문서에서 관리합니다.

## 주제 색인

- [시작](#시작) · [브랜치와 PR](#브랜치와-pr) · [검증](#검증)
- [담당과 리뷰](#담당과-리뷰) · [문서와 데이터](#문서와-데이터)

## 시작

[개발 안내](docs/development/README.md)에서 독립 설치·합성 PoC 실행·기본 검증을 수행합니다.
운영 서비스 구현은 해당 [Notion SRS](docs/README.md#요구사항-정본)와 설계 결정 상태를 따릅니다.

작업 전 `git rev-parse --show-toplevel`, `git status --short --branch`, `git worktree list`로
실제 저장소·브랜치·기존 변경을 확인합니다. 개인 허브에서 작업할 때도 Git 명령은 이 저장소에서 실행합니다.
새 Codex 세션도 같은 경로를 쓰면 작업 트리를 공유합니다. 동시 구현에는 세션별 브랜치와 worktree를
사용하고 파일별 수정 담당을 한 명으로 정합니다. 다른 세션의 변경을 덮거나 공유 checkout의 브랜치를 바꾸지 않습니다.

## 브랜치와 PR

main은 동료가 받아 합성 PoC를 실행·검증할 수 있는 통합 기준선으로 유지합니다.
main 병합과 운영 배포는 별개입니다. 기본 흐름은 다음과 같습니다.

1. 원격을 갱신하고 최신 `origin/main`에서 짧은 작업 브랜치를 만듭니다.
   이름은 `feature/aims-16-explore-sse`, `fix/aims-21-cancel-race`, `docs/pr-workflow`처럼
   목적을 드러냅니다. 한 PR은 한 가지 검증 가능한 결과를 다루며, 보통 1–2일 작업으로 나눕니다.
2. 설명 가능한 단위로 commit하고 첫 검토 가능한 변경이나 세션 종료 전에 작업 브랜치를 push합니다.
   진행 중에는 Draft PR을 열어 미완성 범위와 남은 검사를 적습니다.
   [PR 템플릿](.github/PULL_REQUEST_TEMPLATE.md)에 변경 이유·결과, Plane 작업, 검증 근거를 정리합니다.
3. 검토 준비가 되면 Ready for review로 바꿉니다. 작성자가 최신 diff를 직접 검토하고
   확인한 내용, 확인하지 못한 것, 남은 위험을 PR 본문에 적습니다.
   상대방의 의견이 필요한 변경은 reviewer로 지정해 요청합니다.
4. 최신 변경의 `frontend`·`python-and-docs` 성공을 확인합니다. 상대방 승인은 병합 조건이 아닙니다.
   main이 바뀌면 최신 main을 반영한 결과를 다시 검증합니다. 추가 변경은 다시 검토하고,
   사람·Codex의 지적은 현재 코드와 회귀 근거로 대조한 뒤 처리합니다.
5. 작성자가 squash merge합니다. 병합 후 새 main 커밋의 CI를 확인하고
   Plane에 PR·검증 근거를 연결합니다. 게시나 CI 성공만으로 Done을 판단하지 않습니다.
   상대방은 병합 뒤에도 PR에 의견을 남길 수 있으며, 받은 지적은 후속 PR로 처리합니다.
6. 병합된 브랜치를 다음 작업에 재사용하지 않습니다. 브랜치·worktree는 미보존 변경과
   사용 중인 세션이 없음을 확인한 뒤 정리합니다. 다음 작업은 갱신된 main에서 시작합니다.

PR 본문은 변경 이유·결과와 재현 가능한 검증 근거를 중심으로 씁니다. UI 화면 증거나
계약·데이터·provider 영향은 해당하는 변경에서만 작성합니다. 합성 검증과 실제 자료·모델 검증을
구분하며, 상세 안내는 PR 템플릿을 따릅니다. 형식적인 체크 표시로 검증 결과를 대신하지 않습니다.

이미 공유한 작업 브랜치에 main을 반영할 때는 merge를 기본으로 합니다. 충돌은 작성자가 원인을 확인하고
영향받는 담당자와 해결한 뒤 다시 검증합니다. 공유 브랜치의 rebase·force push는 필요한 경우에만
관련자와 조율하며 main 이력은 다시 쓰지 않습니다.

main 직접 push는 기본 작업 경로로 사용하지 않습니다. 긴급 복구도 우선 fix 브랜치와 PR로 처리합니다.
불가피한 예외는 팀이 담당·사유·최소 검증·복구 방법·사후 검토 시점을 합의해야 하며,
admin 권한을 예외 승인으로 간주하지 않습니다. main 회귀는 후속 fix 또는 revert PR로 복구합니다.

이 규칙은 GitHub의 보호 설정을 자동으로 활성화하지 않습니다. 요금제·실제 설정에서 강제 여부를
확인하고, 서버에서 막지 않는 경우에도 같은 검토·CI 기준을 수동으로 확인합니다.

## 검증

[개발 안내의 검증 절](docs/development/README.md#검증)에 frontend·Python lint, npm 테스트·타입·빌드, backend pytest·pip check와 문서 검사 경로를 모았습니다.
계약 변경은 [PoC 계약 안내](prototype/aims-graph-view-agent/contracts/README.md#authority-and-regeneration)에 따라 원본을 수정하고 생성물과 소비자 검사를 갱신합니다.
테스트 배치와 선택적 개인자료 검사는 [tests 안내](tests/README.md)를 따릅니다. 개인자료 검사는 기본 테스트를 대체하지 않습니다.
테스트를 추가·통합·삭제할 때는 [테스트 기준](docs/development/testing-policy.md)에 따라 보호할 동작과 기존 검사의 차이, 대체 검증 근거를 확인합니다.

[제품 검사](.github/workflows/product-checks.yml)·[제품 웹 검사](.github/workflows/product-web-checks.yml)·[프로토타입 검사](.github/workflows/prototype-checks.yml) workflow가 있다는 사실만으로 GitHub 검사가 통과한 것은 아닙니다. 프로토타입 검사는 `prototype/`, 프로토타입이 설치하는 `services/web/vendor/braces/`, `ruff.toml`, 그 workflow 파일이 바뀐 push·PR에서만 돕니다.
해당 커밋의 실제 실행 결과를 확인합니다. 브랜치 보호나 required checks는 저장소 설정에서 별도로 관리합니다.
PR에서는 최신 head와 base가 반영된 실행을 확인하고, 같은 이름의 작업 브랜치 push 검사와 구분합니다.
main push 검사는 병합 후 통합 결과 확인이며 병합 전 PR 검사나 작성자의 검토를 대신하지 않습니다.

## 담당과 리뷰

구현 책임은 [구성요소 담당표](docs/architecture/README.md#담당과-의존-관계)를 따릅니다.
Graph View·Agent 변경은 영향을 받는 상대 영역과, ingestion 변경은 이동훈과 통합 경계를 교차 검토합니다.
공통 계약·호환성 변경은 두 담당자가 검토하며 Knowledge API/MCP 담당을 임의로 지정하지 않습니다.

원본 저장소의 CODEOWNERS는 확인된 GitHub 계정에만 연결합니다(이 공개본에서는 뺐습니다).
두 담당자를 검토 후보로 두되 구현 책임이나 미정 영역의 담당을 새로 배정하지 않습니다.
자동 검토 요청의 지원·활성 여부를 확인하고, 의견이 필요하면 상대방을 직접 reviewer로 지정합니다.
상대방 승인은 병합 조건이 아니며 교차 검토는 병합 전후 어느 때든 할 수 있습니다.
공통 계약은 작성자의 결정·호환성 근거와 상대 담당자의 명시적 동의를 함께 기록합니다.
CODEOWNERS는 검토 후보를 알리는 용도이며 승인 강제를 뜻하지 않습니다.
[GitHub 공식 동작](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners)을 참고합니다.

Codex의 사전 검토·회귀 확인은 작성자의 검토를 돕는 근거이며 아래 책임자 승인을 대신하지 않습니다.
데이터·권한·provider·배포 경계를 바꾸는 작업에는 해당 책임자의 승인과 필요한 검증 근거를 별도로 확인합니다.

업무·요구사항·구현의 정본 위치는 [문서 색인](docs/README.md#요구사항-정본)에 있습니다.
PR 확인 시 최신 head와 CI·제출 리뷰·inline thread·요약·관련 답글을 확인하고,
구현 해결과 GitHub thread 해결 상태를 별도로 판단합니다.
새 리뷰가 대기 중이면 검토가 모두 끝났다고 보고하지 않습니다.

## 문서와 데이터

새 문서나 수정 문서는 200자 이내 요약과 필요한 주제 색인을 둡니다.
과거 결과를 현재 검증으로 바꾸지 않으며 승인 전 설계를 구현 완료로 표시하지 않습니다.
문서 링크는 이 저장소 안에서 해결되거나 공유 정본 URL을 사용합니다.
같은 명령·담당표·계약 설명을 복제하지 말고 [문서별 담당 주제](docs/README.md#기술-설계)의 해당 절을 연결합니다.

실제 발췌 팩, 개인 기획·회의 문서, 비밀값, 로컬 설정, 로그, 가상환경과 빌드 산출물은 Git에 넣지 않습니다.
[로컬 데이터 설정](docs/development/local-data.md)을 따릅니다. `.gitattributes`를 추가해도
기존 파일 전체에 `git add --renormalize`를 실행하지 않습니다.
