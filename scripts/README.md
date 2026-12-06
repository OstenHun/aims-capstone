# 문서 검사 도구

> 요약: Python 표준 라이브러리로 로컬 Markdown 링크·앵커·탐색 경로를 읽기 전용 검사합니다. 기본 루트는 이 저장소이며 개인 허브는 --root로 명시할 때만 검사합니다.

## 주제 색인

- [저장소 검사](#저장소-검사) · [다른 문서 루트](#다른-문서-루트) · [한계](#한계)

## 저장소 검사

저장소 루트에서 실행합니다.

```powershell
python -B scripts/check_docs.py --orphans
python -B scripts/check_docs.py --inventory
python -B -m unittest discover -s scripts/tests -v
```

## 다른 문서 루트

```powershell
python -B scripts/check_docs.py --root "C:\your-private-hub" --exclude 0.1.0.md --orphans
```

경로는 예시입니다. `--exclude`는 복구를 뜻하지 않으며 기존 오류를 구분할 때 명시적으로 사용합니다.
개인 허브는 팀원의 필수 환경이 아닙니다.

## 한계

네트워크 요청·파일 수정 없이 Markdown 링크와 앵커를 검사합니다.
외부 URL 접근성·정본 승인 상태·백틱 내 실행 명령을 검증하지 않습니다.
`--orphans`는 루트 README에서 도달하지 못한 문서로, 링크 오류와 구분합니다.
완전한 Markdown/HTML 렌더러는 아니며 가상환경·.git·설치물·캐시·모델은 제외합니다.

[기여 안내](../CONTRIBUTING.md) · [기술 문서 색인](../docs/README.md)
