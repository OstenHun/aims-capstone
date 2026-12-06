# PoC 설치·실행·검증

> 요약: 참고용으로 보관하는 합성 Graph View PoC의 설치·실행·검증 명령입니다. 제품(질문 서버·수집기·웹) 개발은 각 서비스 README를 따르고, 이 문서는 PoC를 다시 돌려 볼 때만 씁니다.

## 주제 색인

- [준비](#준비) · [합성 PoC 실행](#합성-poc-실행) · [검증](#검증) · [재현성과 환경 문제](#재현성과-환경-문제)

제품 Agent의 첫 실행 단위는 별도 [Agent 실행·검증 안내](../../services/agent/README.md#실행과-검증)를 따른다.
PoC 실행이나 `/explore` 서버 실행 없이 합성 근거 기반 서버 함수를 검증할 수 있다.
그래프를 탐색하며 질문·답변·인용·취소를 확인하려면 [제품 웹 안내](../../services/web/README.md)를 따른다.
제품 웹은 기존 PoC의 `/explore` 및 mock 연결과 별개다.

## 준비

[공유 저장소](https://github.com/Aolda/aolda-aims-knowledge-infra)를 원하는 로컬 위치에 clone하고 사용할 브랜치·커밋을 확인합니다.
개인 허브와 상위 폴더 구조는 필요하지 않습니다. 로컬 커밋과 원격 게시 상태는 구분합니다.

Windows에서는 PowerShell 7, Node.js 24 LTS/npm 11.x, Python 3.11 이상을 사용합니다.
이 문서의 명령은 Windows 기준입니다. Linux 작업은 Linux 파일시스템의 별도 clone에서 수행하고,
Windows 작업 트리를 WSL과 함께 사용하지 않습니다.

## 합성 PoC 실행

저장소 루트에서 첫 번째 PowerShell 창으로 backend를 설치·실행합니다.
가상환경 생성과 의존성 설치는 최초 실행 또는 환경 재생성 시 수행합니다.

```powershell
Set-Location prototype/aims-graph-view-agent/backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
$env:AIMS_LOCAL_DATASETS = "1"
.\.venv\Scripts\python.exe -m uvicorn aims_graph_agent.app:app --app-dir src --host 127.0.0.1 --port 8000 --no-access-log
```

두 번째 PowerShell 창도 저장소 루트에서 시작하여 frontend를 설치·실행합니다.

```powershell
Set-Location prototype/aims-graph-view-agent/frontend
npm ci
$env:AIMS_AGENT_BASE_URL = "http://127.0.0.1:8000"
npm run dev
```

`http://127.0.0.1:3000/explore`에서 기본 합성 자료를 선택합니다. 기존 SSE 데모는 `/`, 성능 실험은 `/benchmark`입니다.
SSE API 연결을 확인할 때는 `live` 모드를 사용합니다. `auto`의 mock fallback은 API 연결 성공의 증거가 아닙니다.
[화면·연결 모드](../../prototype/aims-graph-view-agent/frontend/README.md#연결-모드)에서 동작 차이를 확인합니다.

### 선택적 AOLDA LiteLLM 답변

기본 실행은 외부 모델을 호출하지 않습니다. 합성 Thanos fixture에 한정된 AOLDA
LiteLLM 답변 경로는 [백엔드 안내](../../prototype/aims-graph-view-agent/backend/README.md#optional-aolda-litellm-answer-path)를
따릅니다. 비밀값이 없는 `.env.example`만 Git에 두고, 발급된 AIMS 범위 virtual key는
무시되는 `.env.local`의 `AOLDA_AIMS_API_KEY`에만 저장합니다. 이 모드의 Uvicorn 명령은
backend 폴더에서 다음과 같습니다.

```powershell
.\.venv\Scripts\python.exe -m uvicorn aims_graph_agent.app:app --app-dir src --host 127.0.0.1 --port 8000 --no-access-log --env-file .env.local
```

실제 자료, 평가 정답, LiteLLM master key, provider key, ChatGPT 쿠키·구독 정보는 이
경로에 넣지 않습니다. `AIMS_LLM_ENABLED=1`은 질문이 승인된 외부 gateway로 전송된다는
명시적 선택이며, 현재 구현은 허용 목록과 정확히 일치하는 합성 질문만 전송합니다.
기본 질문은 `AMS에서 Thanos를 왜 도입했어?`입니다. 질문 뒤에 다른 내용을 붙이거나
실제 자료를 입력하면 모델을 호출하지 않습니다. 허용 질문 목록은 백엔드 안내에서 확인합니다.

실제 답변 연결은 기존 `/` SSE 데모의 `live` 모드에서 확인합니다. `/explore`의 대화 UI는
별도의 모의 드라이버를 사용하므로 해당 화면의 SSE 통합은 후속 작업입니다. 모델 오류나
미완료 응답은 실패로 끝나며, 모델 대기 중 취소하면 뒤늦은 Graph 명령을 적용하지 않습니다.

로컬 snapshot·원문 resolver는 live Notion/API 연결이 아닙니다. 실제 자료는
[개인 로컬 데이터 설정](local-data.md)으로만 사용합니다.

## 검증

개발 서버를 실행한 창과 별도의 터미널을 사용합니다. 아래 명령은 위에서 의존성을 설치한 뒤 실행합니다.

frontend 폴더:

```powershell
npm run lint
npm test
npm run typecheck
npm run build
```

backend 폴더:

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m pip check
```

Python lint는 저장소 루트에서 실행합니다. backend의 `[test]` 설치에 고정 버전 Ruff가 포함됩니다.
backend 소스·테스트·계약 생성기와 공용 scripts/tests, 선택적 integration 테스트 코드를 검사하며 개인자료 검사를 실행하지 않습니다.

```powershell
.\prototype\aims-graph-view-agent\backend\.venv\Scripts\python.exe -m ruff check prototype/aims-graph-view-agent/backend services/agent scripts tests
```

lint 정책은 frontend의 `eslint.config.mjs`와 루트 `ruff.toml`에서 관리합니다.
ESLint 10.10.0에서 [Next.js 플러그인 직접 구성](https://nextjs.org/docs/app/api-reference/config/eslint)을 사용하며 경고도 실패로 처리합니다.
`eslint-config-next` 대신 Next.js Core Web Vitals·공식 React Hooks·TypeScript 권장 규칙을 직접 조합합니다.
React는 `eslint-plugin-react-x`·`react-jsx`·`react-dom`, import는 `eslint-plugin-import-x`,
접근성은 `eslint-plugin-jsx-a11y-x`로 검사합니다. 버전은 `package.json`과 잠금 파일에 고정합니다.

| 이전 검사 | 전환 후 담당과 차이 |
|---|---|
| Next.js·Hooks·TypeScript | 기존 활성 규칙 유지 |
| 익명 default export·접근성 6개 규칙 | import-x·jsx-a11y-x의 대응 규칙과 기존 옵션 유지 |
| React key·표시 이름·children·주석·위험한 HTML·state 변경 | react-x·react-jsx·react-dom 대응 규칙 |
| JSX 중복 속성·미정의 컴포넌트 | TypeScript typecheck가 담당하며 오류 예제로 검증 |
| JSX 변수 사용·React import | TypeScript parser와 자동 JSX runtime이 담당 |
| 폐기된 React API | 생명주기·findDOMNode·render·hydrate 대응 규칙; 기존 no-deprecated와 완전히 동일하지 않음 |
| isMounted·문자열 ref | React 19 타입 검사 범위에 포함; any·JavaScript에 대한 기존 lint와 동등하지 않음 |
| JSX 텍스트 entity 표기·클래스 render 반환 강제 | 직접 대응 규칙 없음. 현재 함수형 TSX 코드의 검사를 유지하되 이 두 legacy 규칙은 이관하지 않음 |

`npm run lint`는 실제 소스 검사 후 잘못된 코드·정상 코드에 대한 구성 회귀 검사 16개도 실행합니다.
접근성 대체 플러그인은 0.x 버전이므로 업데이트 때 위 검사와 규칙 옵션을 재확인합니다.
[Ruff 규칙](https://docs.astral.sh/ruff/rules/)은 `E4/E7/E9/F` 오류 검사와 `B`(bugbear)를 명시적으로 선택하고 Python 3.11 문법을 기준으로 검사합니다.
전체 재포맷을 피하기 위해 Prettier·Ruff formatter와 format gate는 도입하지 않습니다.
규칙 예외는 동작을 보존해야 하는 정확한 줄에 이유를 기록하며 전역 비활성화하지 않습니다.

문서 변경은 저장소 루트에서 [문서 검사 명령](../../scripts/README.md#저장소-검사)을 실행합니다.
계약 변경은 [PoC 계약 재생성·일치 검사](../../prototype/aims-graph-view-agent/contracts/README.md#authority-and-regeneration)를 따릅니다.
실제 개인자료 검사는 기본 테스트와 분리된 [선택적 integration 검사](../../tests/README.md#integration)입니다.

CI는 세 workflow로 나뉩니다. [제품 검사](../../.github/workflows/product-checks.yml)는 질문 서버·수집기 lint와 테스트, Notion 검색 통합, 문서 검사를 모든 push·PR에서 돌립니다. [제품 웹 검사](../../.github/workflows/product-web-checks.yml)는 `services/web`을, [프로토타입 검사](../../.github/workflows/prototype-checks.yml)는 Graph View PoC의 backend·frontend를 `prototype/`, `services/web/vendor/braces/`, `ruff.toml`, 그 workflow 파일이 바뀔 때만 돌립니다. 각 job은 15분으로 제한하며 같은 이벤트·브랜치/PR의 이전 실행은 취소합니다.
실제 실행 결과와 리뷰 확인 방법은 [기여 안내](../../CONTRIBUTING.md#검증)에 있습니다.

## 재현성과 환경 문제

`npm ci`는 `package-lock.json`의 전체 설치 버전·무결성을 사용합니다. 직접 의존성은 `package.json`에 있습니다.
Python의 `pyproject.toml`에는 직접 의존성 pin만 있고 전이 의존성·build backend lock은 없으므로 설치 시점에 따라 환경이 달라질 수 있습니다.
검증 보고에는 Python/Node/npm 버전과 설치 결과를 남깁니다. 기존 가상환경·node_modules를 복사하지 말고 새 위치에서 재생성합니다.

Vitest 4.1.12와 현재 Vite의 Node 요구 범위를 반영했습니다. frontend는 ESM(`type: module`)으로 설정합니다. 지원 범위는 frontend `package.json`의 `engines`를 따릅니다.
React lint 플러그인의 Node 요구 범위에 맞춰 Node 22.13 이상(22.x) 또는 24 이상을 사용합니다.
import-x의 resolver가 사용하는 `unrs-resolver@1.12.2` 설치 스크립트만 프로젝트에서 허용합니다.
backend 테스트는 Starlette가 권장하는 `httpx2`를 사용합니다. Starlette 1.6.0 내부의
`anyio.abc.BlockingPortal` 폐기 경고는 [공식 수정 커밋](https://github.com/Kludex/starlette/commit/bbee894422c6cc1306327335ae385b901ccfec13)이 있으나 정식 배포에는 미반영입니다.
2026-09-17 확인 기준 최신 배포는 1.6.0입니다. 수정 커밋 버전에는 배포판 이후 다른 변경도 포함되므로 정식 수정 릴리스를 기다리며, 경고를 숨기거나 별도 패치를 적용하지 않습니다.

Windows에서 sandbox와 일반 계정이 만든 pytest 캐시를 섞으면 접근 권한 경고가 발생할 수 있습니다.
같은 실행 계정을 유지하고, 기존 캐시에 접근할 수 없다면 backend 폴더에서 새 캐시 경로를 지정합니다.

```powershell
$taskCache = Join-Path $env:TEMP ("aims-pytest-cache-" + [guid]::NewGuid().ToString("N"))
.\.venv\Scripts\python.exe -m pytest -o "cache_dir=$taskCache"
```

Google Drive 동기화 폴더에서 `npm ci`가 `TAR_ENTRY_ERROR`, `EBADF`, `EPERM`으로 실패하면
소스를 로컬 비동기화 경로에 복사한 뒤 같은 `package-lock.json`으로 설치합니다.

frontend 작업에 적용되는 Next.js 자동 생성 안내는
[AGENTS.md](../../prototype/aims-graph-view-agent/frontend/AGENTS.md)와 [CLAUDE.md](../../prototype/aims-graph-view-agent/frontend/CLAUDE.md)에 있습니다.
