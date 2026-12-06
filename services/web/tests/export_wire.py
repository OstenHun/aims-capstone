"""Export deterministic examples from the authoritative Agent; --check detects drift."""
import argparse
import asyncio
import json
from pathlib import Path

from aims_agent.knowledge import AuthContext, FakeKnowledge
from aims_agent.models import Evidence, RunRequest
from aims_agent.provider_tasks import ProviderTasks
from aims_agent.runner import run_agent


async def examples():
    result = {}
    for name, question in [("answered", "합성 테스트 프로젝트는 무엇을 검증하나요?"), ("abstained", "없는 질문")]:
        owner = ProviderTasks()
        try:
            events = []
            async for event in run_agent(
                RunRequest(thread_id="synthetic-thread", question=question),
                AuthContext("synthetic-user", frozenset({"synthetic-thread"})),
                FakeKnowledge(), provider_tasks=owner, run_id="run-web-test",
            ):
                data = event.model_dump()
                data["timestamp"] = "2026-10-15T00:00:00+00:00"
                if "answer_id" in data["payload"]:
                    data["payload"]["answer_id"] = "answer-web-test"
                events.append(data)
            result[name] = events
        finally:
            await owner.aclose()
    return json.dumps(result, ensure_ascii=False, indent=2) + "\n"


async def graph_examples():
    knowledge = FakeKnowledge()
    identity = AuthContext("synthetic-user", frozenset({"synthetic-thread"}))
    snapshot = await knowledge.graph_snapshot(identity)
    request = RunRequest(thread_id="synthetic-thread", question=snapshot.context_question,
        graph_context={"kind": "node", "id": "technology-thanos", "dataset_id": snapshot.dataset_id,
                       "generation": snapshot.generation})
    bundle = await knowledge.retrieve(request.question, identity, request.graph_context)
    sources = [(await knowledge.resolve(Evidence.model_validate(item), identity)).model_dump()
               for item in bundle["evidence"]]
    events = []
    async with ProviderTasks() as owner:
        async for event in run_agent(request, identity, knowledge, graph=knowledge,
                                     provider_tasks=owner, run_id="run-web-test"):
            data = event.model_dump()
            data["timestamp"] = "2026-10-15T00:00:00+00:00"
            if "answer_id" in data["payload"]:
                data["payload"]["answer_id"] = "answer-web-test"
            events.append(data)
    return json.dumps({"snapshot": snapshot.model_dump(), "request": request.model_dump(),
                      "bundle": bundle, "sources": sources, "events": events}, ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for name, export in [("wire.json", examples), ("graph-wire.json", graph_examples)]:
        target = Path(__file__).with_name(name)
        content = asyncio.run(export())
        if args.check:
            if not target.exists() or target.read_text(encoding="utf-8") != content:
                raise SystemExit(f"{name} changed; review the web consumer and regenerate examples")
        else:
            target.write_text(content, encoding="utf-8")
