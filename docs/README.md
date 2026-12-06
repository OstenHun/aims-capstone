# AIMS 문서 색인

> 요약: 요구사항·설계·실행·검증의 정본 위치를 안내합니다. 현재 실행 구현은 Graph View PoC와 합성 근거 기반 Agent이며, 제품 코드의 수정 위치와 후속 개발은 제품 Agent 개발 안내에서 확인합니다.

## 주제 색인

- [요구사항 정본](#요구사항-정본) · [기술 설계](#기술-설계) · [PoC 실행과 검증](#poc-실행과-검증)

## 요구사항 정본

- PRD·SRS 등 요구사항 문서는 동아리 내부 Notion에 있어 이 공개본에는 포함하지 않습니다.

업무 상태는 기존 Plane, 제품·SRS는 Notion, 기술 구현·테스트는 Git에서 관리합니다.
게시 위치를 승인 완료로 간주하지 않습니다. 적용 요구사항·결정 상태는 해당 정본에서 확인합니다.
개인 기획문서와 과거 GitHub Issues 기반 계획은 공유 구현의 정본이 아닙니다.

## 기술 설계

각 설명은 아래 문서 한곳에서 관리하고 다른 진입점에서는 링크로 안내합니다.

| 담당 주제 | 문서 |
|---|---|
| 구성요소 담당·목표 구조·설계안·출시 목표 | [설계 개요](architecture/README.md) |
| 실제 Agent의 실행·도구·근거·취소 경계 | [Agent 설계](architecture/agent.md) |
| 결정 상태와 배경 | [ADR 색인](adr/README.md) |
| 향후 공통 계약의 원본·변경 절차 | [공통 계약](../contracts/README.md) |
| 서비스별 구현 위치 | [services 안내](../services/README.md) |
| 제품 Agent의 확장 구조·후속 개발 순서 | [제품 Agent 개발 안내](development/product-agent.md) |
| Agent HTTP 실행·시험용 명세·취소·전송 수명 | [HTTP·SSE 안내](development/agent-http.md) |
| 현재 Agent의 실행·코드 읽기·수정 위치 | [Agent README](../services/agent/README.md) |
| 평가 자료와 runner의 경계 | [evaluation 안내](../evaluation/README.md) |

## PoC 실행과 검증

| 담당 주제 | 문서 |
|---|---|
| 공통 설치·실행·기본 검증 명령 | [개발 안내](development/README.md) |
| PoC 범위·검증 흐름·컴포넌트 위치 | [PoC 개요](../prototype/aims-graph-view-agent/README.md) |
| 실제 자료의 로컬 설정·제한 | [개인 로컬 데이터](development/local-data.md) |
| 교차 리뷰·변경 검증·기여 규칙 | [CONTRIBUTING](../CONTRIBUTING.md) |
| 문서 링크 검사 명령·도구의 한계 | [scripts 안내](../scripts/README.md) |
| 테스트 배치·선택적 개인자료 검사 | [tests 안내](../tests/README.md) |
| 테스트 추가·유지·축소 판단 | [테스트 기준](development/testing-policy.md) |
| Agent 테스트 중복·구현 결합 점검 기록 | [2026-10-15 점검](development/test-audit-2026-10-15.md) |

과거 개인 QA 자료는 저장소에 포함하지 않습니다. 실행 명령과 실제 검사 출력으로 현재 결과를 확인하며,
과거 PoC 수치는 운영 성능·배포 준비의 증거가 아닙니다.
