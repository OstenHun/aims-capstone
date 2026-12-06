# 공통 계약

> 요약: ingestion·조회·Agent가 공유할 계약의 정본과 검토 절차를 정합니다. 현재 운영 schema는 확정되지 않았으며 PoC 계약을 복제하거나 운영 계약으로 승격하지 않습니다.

## 주제 색인

- [예정된 위치](#예정된-위치) · [변경 절차](#변경-절차) · [현재 PoC](#현재-poc)

## 예정된 위치

| 위치 | 향후 다룰 경계 | 현재 |
|---|---|---|
| `source/` | 원문 식별·버전·메타데이터 | SRS·설계 후 생성 |
| `normalized/` | 정규화된 결과 | SRS·설계 후 생성 |
| `knowledge-api/` | 근거 조회 요청·응답 | 담당·계약 미정 |
| `agent/` | Agent 요청·응답·이벤트·취소 | [의미 계약 초안](../docs/architecture/agent-contract-draft.md) 검토 중, 공동 검토 후 생성 |

빈 schema·가짜 API를 생성하지 않습니다. 산출물마다 원본과 생성물, 생성 명령과 소비자를
지정하며 계약의 정본을 하나로 유지합니다.

## 변경 절차

Notion SRS와 연계 요구사항을 확인하고 두 담당자가 호환성·버전·실패 동작을 함께 검토합니다.
생성물이 있다면 원본에서 재생성하고 소비자 측 테스트와 계약 불일치 검사를 함께 갱신합니다.
운영 권한·데이터 전송 결정은 폴더 생성으로 승인되지 않습니다.

## 현재 PoC

[PoC 계약 안내](../prototype/aims-graph-view-agent/contracts/README.md)의
Pydantic 모델이 원본, JSON Schema가 생성물입니다. 기존 위치와 drift test를 유지합니다.
공통 contracts에 같은 모델·JSON을 복사하지 않습니다.

실제 Agent의 [파이프라인 필드 대응과 미결정](../docs/architecture/agent.md#파이프라인과-연결)은
설계 문서에서 검토합니다. 의미 계약 초안은 운영 schema가 아니며 승인된 원본·생성물·소비자
검사가 생길 때까지 `agent/`나 `knowledge-api/`의 빈 계약을 만들지 않습니다.

Notion 완료 문서 수집과 제품 검색은 [원문 구간·공개 버전 계약](source/notion-search.md)을 공유합니다.
