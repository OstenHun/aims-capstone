# braces 로컬 유지보수 패치

요약: Next 린트의 기존 glob 해석을 보존하면서 과도한 중첩과 순환 AST를 명시적으로 거부한다. braces 3.0.3의 MIT 소스에 적용한 프로젝트 전용 패치이며 공식 수정 릴리스가 아니다.

## 원본과 적용 범위

- 원본: [micromatch/braces 3.0.3](https://github.com/micromatch/braces/tree/74b2db2938fad48a2ea54a9c8bf27a37a62c350d), commit `74b2db2938fad48a2ea54a9c8bf27a37a62c350d`.
- npm 원본 무결성: `sha512-yQbXgO/OSZVD2IsiLlro+7Hf6Q18EJrKSEsdoMzKePKXct3gvD8oLcOQdIzGupr5Fj+EDe8gO/lxc1BzfMpxvA==`.
- `index.js`, `lib`, `LICENSE`를 원본에서 가져왔다. 원본 테스트·개발 의존성은 배포하지 않는다.
- 패키지는 `@aolda/braces@3.0.3-aims.1`이며 `private: true`로 둔다. 외부 레지스트리에 게시하지 않는다.
- 제품 웹과 PoC 모두 `@next/eslint-plugin-next@16.4.2 → fast-glob@3.3.1 → micromatch@4.0.8 → braces` 경로에만 override를 둔다. 각 앱의 로컬 개발 의존성을 `$braces`로 참조하여 npm의 파일 경로 해석과 중복 설치를 고정한다. PoC는 이 디렉터리를 상대 경로로 재사용하므로 저장소 전체가 있어야 설치할 수 있다.
- 검토 계기: [GHSA-vfj7-8cjw-p6xm](https://github.com/advisories/GHSA-vfj7-8cjw-p6xm). 2026-10-19 확인 당시 공식 수정 버전은 없었다. 이 공지는 실질적으로 악용 가능한 취약점이 아니라는 이유로 2026-10-23 철회됐다.
- 이 패치는 프로젝트의 린트 입력에 깊이·순환 제한을 적용하는 유지보수 정책으로 남긴다. 철회된 공지의 현재 취약점을 수정했다는 근거로 사용하지 않으며, 아래의 호환성 제한과 보호 범위를 유지한다.

## 변경한 동작

`lib/guard.js`를 추가하고 `parse`, `compile`, `expand`, `stringify`에서 호출한다. 원래의 범위 확장, glob 순회, 문자 해석 알고리즘은 유지한다.

- 파서가 실제 여는 괄호를 처리할 때 중괄호·소괄호를 합쳐 **128단계**까지만 허용한다. 인용·이스케이프·문자 클래스 안의 리터럴 괄호는 세지 않는다.
- 재귀 AST 진입점은 반복문으로 자식 깊이와 현재 경로의 순환을 검사한다. 루트 깊이는 0이고 가장 깊은 리프는 129까지 허용한다. 직접 `lib/*`를 호출해도 검사한다.
- `expand`가 따라가는 부모 체인도 검사한다. 정상 파서가 남기는 이전 부모 참조와 `prev` 역참조는 순환으로 오인하지 않는다.
- 직접 전달하는 AST도 파서와 같은 배열 `nodes`·문자열 `value` 형태여야 한다. 다른 표현형은 `TypeError`와 `ERR_BRACES_AST`로 거부한다. 외부 부모에서 물려받은 확장 queue도 배열 깊이·순환을 검사하며 리프에는 원시 값만 허용한다.
- 초과 깊이는 `RangeError`와 `ERR_BRACES_DEPTH`, 순환은 `RangeError`와 `ERR_BRACES_CYCLE`로 실패한다. 결과를 자르거나 검사 대상 경로를 조용히 생략하지 않는다. 옵션으로 안전 상한을 해제할 수 없다.
- 깊이 상한은 유지보수 정책이다. 기존에 허용되던 128단계 초과 패턴도 명시적으로 실패한다. 일반적인 카테시안 확장량 제한, 임의 getter/proxy의 실행, 내부 `utils.flatten` 직접 호출까지 안전하게 만드는 범용 샌드박스는 아니다.

## 검증과 유지보수

제품 웹 디렉터리에서 `npm ci`, `npm test -- tests/lint-dependencies.test.ts`, `npm run typecheck`, `npm run lint`, `npm run build`를 실행한다. 기존 브라우저 회귀는 `npm run test:browser`를 사용한다.

PoC는 `.npmrc`의 `install-links=true`로 이 소스를 자체 `node_modules`에 패키징 설치한다. 제품 웹의 설치 여부에 의존하지 않으며 `npm ls --all`로 하위 의존성 누락을 검사한다. `npm ci` 후 `npm test -- tests/lint-dependencies.test.ts`로 실제 린트 의존 경로, 과도한 중첩·순환 AST 거부와 정상 확장을 검사한다. 전체 파서 동작과 실제 린트 진단의 상세 회귀는 제품 웹 검사가 소유한다.

집중 테스트는 실제 Next 의존성 해석, 제한된 스택의 악성 입력, 직접 AST·순환 부모, 정상 문법과 옵션, 실제 `rootDir` 선택 및 `no-html-link-for-pages` 진단을 확인한다. 원본 3.0.3의 Mocha 테스트도 별도 임시 checkout에 이 `lib`를 적용해 실행한다.

외부 소스 사본인 이 디렉터리만 애플리케이션 ESLint 대상에서 제외한다. 기존 소스의 규칙과 대상은 바꾸지 않는다. 패치 코드는 집중 테스트의 실제 import·실행과 원본 테스트로 검증한다. 패키지 이름이 달라져 audit 경고가 사라지는 사실만으로 수정 성공을 판단하지 않는다.

Next 플러그인 또는 중간 의존성을 올릴 때 override 경로와 집중 테스트를 함께 검토한다. 공식 수정 릴리스나 동작이 같은 안전한 대체 경로가 나오면 악성 입력 및 린트 회귀를 통과한 뒤 이 디렉터리, 직접 의존성, override, 해당 ignore를 함께 제거한다.
