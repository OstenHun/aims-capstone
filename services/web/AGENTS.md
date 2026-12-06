# 제품 웹 작업 지침

> 요약: 제품 웹은 합성 Agent 계약만 사용한다. 실행·편집·검증은 README에서 확인하고, Next.js 코드는 설치된 버전의 아래 지침을 따른다. PoC mock·resolver는 제품 런타임에 가져오지 않는다.

[실행·편집·검증 안내](README.md)를 먼저 확인한다.

<!-- BEGIN:nextjs-agent-rules -->

# This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->
