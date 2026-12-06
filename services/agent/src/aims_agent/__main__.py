"""Print synthetic SSE; --llm opts into bounded AOLDA evidence selection."""
import argparse
import asyncio
import os
import sys

from pydantic import ValidationError

from .knowledge import AuthContext, FakeKnowledge
from .models import RunRequest
from .provider_tasks import ProviderTasks
from .runner import RunBudget, run_agent


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="?", default="합성 테스트 프로젝트는 무엇을 검증하나요?")
    parser.add_argument("--llm", action="store_true", help="AOLDA gateway로 합성 근거를 한 번 선택")
    args = parser.parse_args()
    try:
        request = RunRequest(thread_id="synthetic-thread", question=args.question)
    except ValidationError:
        parser.error("Question must contain 1 to 1000 characters")
    identity = AuthContext("synthetic-user", frozenset({request.thread_id}))
    gateway = None
    if args.llm:
        # 기본 CLI는 모델 패키지와 자격증명·환경 설정을 읽지 않는다.
        try:
            from .aolda_gateway import AoldaGateway, AoldaSettings, GatewayConfigurationError
        except ModuleNotFoundError as exc:
            if exc.name != "httpx2":
                raise
            parser.error('Install the LLM extra first: pip install -e ".[llm]"')
        try:
            settings = AoldaSettings.from_environment(os.environ)
        except GatewayConfigurationError as exc:
            parser.error(str(exc))
        gateway = AoldaGateway(settings)
    try:
        async with ProviderTasks() as provider_tasks:
            async for event in run_agent(
                request, identity, FakeKnowledge(), provider_tasks=provider_tasks, gateway=gateway,
                budget=RunBudget(timeout_seconds=30) if gateway is not None else None,
            ):
                print(event.to_sse(), end="", flush=True)
    finally:
        if gateway is not None:
            await gateway.aclose()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
