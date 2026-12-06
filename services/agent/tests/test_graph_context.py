"""Graph and Agent share provenance; client context is a reference, not evidence."""
import asyncio
import json

import pytest

from aims_agent.app import create_app
from aims_agent.knowledge import AuthContext, FakeKnowledge
from aims_agent.models import AnswerStarted
from http_helpers import Exchange, authenticate


async def get_graph(app, thread="synthetic-thread"):
    exchange = Exchange(app, path="/experimental/graph", method="GET", raw=b"")
    exchange.scope["query_string"] = f"thread_id={thread}".encode()
    return await exchange.start().wait()


def test_shared_snapshot_and_every_node_and_edge_resolve_to_exact_citations():
    async def scenario():
        knowledge = FakeKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge, graph=knowledge)
        async with app.router.lifespan_context(app):
            response = await get_graph(app)
            assert response.status == 200
            assert response.headers[b"cache-control"] == b"no-store"
            graph = json.loads(response.body)
            for kind, items in [("node", graph["nodes"]), ("edge", graph["edges"])]:
                for target in items:
                    selection = {"kind": kind, "id": target["id"]}
                    exchange = await Exchange(app, payload={"thread_id": "synthetic-thread",
                        "question": graph["context_question"], "graph_context": {
                            **selection, "dataset_id": graph["dataset_id"], "generation": graph["generation"],
                        }}).start().wait()
                    assert exchange.events[-1].payload["outcome"] == "answered"
                    answer = AnswerStarted.model_validate(next(e.payload for e in exchange.events if e.type == "answer.started"))
                    assert answer.generation == graph["generation"]
                    expected = [b["citation"] for b in graph["bindings"] if selection in b["targets"]]
                    assert [c.model_dump() for c in answer.citations] == expected
                    for citation in answer.citations:
                        source = next(s for s in knowledge._pack["sources"] if s["source_id"] == citation.source_id and s["block_id"] == citation.locator.block_id)
                        excerpt = source["text"][citation.locator.start:citation.locator.end]
                        assert any(e.type == "answer.delta" and e.payload["text"].endswith(excerpt) for e in exchange.events)
            assert app.state.runs.active_count == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("patch,status", [
    ({"id": "missing"}, 200), ({"kind": "edge", "id": "technology-thanos"}, 200),
    ({"dataset_id": "other"}, 200), ({"generation": "old"}, 200),
    ({"excerpt": "client supplied fact"}, 422), ({"kind": "script"}, 422),
])
def test_forged_context_never_publishes_answer(patch, status):
    async def scenario():
        app = create_app(authenticate=authenticate)
        async with app.router.lifespan_context(app):
            exchange = await Exchange(app, payload={"thread_id": "synthetic-thread",
                "question": "선택한 항목의 근거를 알려줘.", "graph_context": {
                    "kind": "node", "id": "technology-thanos", "dataset_id": "synthetic-ams",
                    "generation": "synthetic-generation-1", **patch,
                }}).start().wait()
            assert exchange.status == status
            assert not any(e.type.startswith("answer.") for e in exchange.events)
            if status == 200:
                assert exchange.events[-1].type == "run.error"
                assert exchange.events[-1].payload["code"] == ("invalid_generation" if "generation" in patch else "invalid_provenance")
    asyncio.run(scenario())


@pytest.mark.parametrize("question", ["없는 질문", "OpenSearch 도입이 확정됐나요?"])
def test_context_does_not_answer_unrelated_or_unknown_questions(question):
    async def scenario():
        app = create_app(authenticate=authenticate)
        async with app.router.lifespan_context(app):
            exchange = await Exchange(app, payload={"thread_id": "synthetic-thread", "question": question,
                "graph_context": {"kind": "node", "id": "technology-thanos", "dataset_id": "synthetic-ams", "generation": "synthetic-generation-1"}}).start().wait()
            assert exchange.events[-1].payload["outcome"] == "abstained"
    asyncio.run(scenario())


def test_runner_rejects_adapter_ignoring_selected_generation():
    async def scenario():
        class StaleKnowledge(FakeKnowledge):
            async def retrieve(self, question, identity, context=None):
                return await super().retrieve(self._pack["questions"][0], identity)
        knowledge = StaleKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge, graph=knowledge)
        async with app.router.lifespan_context(app):
            result = await Exchange(app, payload={"thread_id": "synthetic-thread", "question": "question",
                "graph_context": {"kind": "node", "id": "technology-thanos", "dataset_id": "synthetic-ams", "generation": "another-generation"}}).start().wait()
            assert result.events[-1].payload["code"] == "invalid_generation"
            assert not any(e.type.startswith("answer.") for e in result.events)
    asyncio.run(scenario())


@pytest.mark.parametrize("fault", ["unrelated", "source", "version", "block", "range", "missing_graph"])
def test_consumer_rejects_adapter_ignoring_selection_even_in_same_generation(fault):
    async def scenario():
        class UnreliableKnowledge(FakeKnowledge):
            async def retrieve(self, question, identity, context=None):
                # Valid-looking same-generation results need independent binding checks.
                result = await super().retrieve(self._pack["graph"]["example_question"], identity)
                if fault == "unrelated":
                    result["evidence"] = [self._pack["graph_evidence"][-1]["evidence"]]
                elif fault == "source":
                    result["evidence"][0]["source_id"] = "other"
                elif fault == "version":
                    result["evidence"][0]["source_version"] = "other"
                elif fault == "block":
                    result["evidence"][0]["locator"]["block_id"] = "other"
                elif fault == "range":
                    result["evidence"][0]["locator"]["end"] -= 1
                return result

            async def resolve(self, evidence, identity):
                # A source with matching text alone must not authorize a different graph path.
                from aims_agent.models import Source
                return Source(source_id=evidence.source_id, source_version=evidence.source_version,
                    generation=evidence.generation, block_id=evidence.locator.block_id, text=evidence.excerpt)

        knowledge = UnreliableKnowledge()
        # A trustworthy graph provider and an unreliable search provider are separate.
        graph = FakeKnowledge()
        app = create_app(authenticate=authenticate, knowledge=knowledge,
                         graph=None if fault == "missing_graph" else graph)
        async with app.router.lifespan_context(app):
            response = await Exchange(app, payload={"thread_id": "synthetic-thread",
                "question": "선택한 항목의 근거를 알려줘.", "graph_context": {
                    "kind": "node", "id": "technology-thanos", "dataset_id": "synthetic-ams",
                    "generation": "synthetic-generation-1",
                }}).start().wait()
            assert response.events[-1].payload["code"] == "invalid_provenance"
            assert not any(e.type.startswith("answer.") for e in response.events)
    asyncio.run(scenario())


@pytest.mark.parametrize("failure,status", [("auth", 401), ("thread", 404), ("adapter", 503), ("revoked", 404), ("policy", 404), ("corrupt", 503), ("endpoint", 503)])
def test_graph_fails_closed_and_rechecks_access_after_lookup(failure, status):
    async def scenario():
        identity = AuthContext("user", frozenset({"synthetic-thread"}))
        async def auth(request):
            return identity
        class Knowledge(FakeKnowledge):
            async def graph_snapshot(self, identity):
                result = await super().graph_snapshot(identity)
                if failure == "revoked":
                    identity.active = False
                if failure == "policy":
                    identity.policy_revision = "changed"
                return result
        knowledge = Knowledge()
        if failure == "corrupt":
            knowledge._pack["graph_evidence"][0]["evidence"]["locator"]["end"] -= 1
        if failure == "endpoint":
            knowledge._pack["graph"]["edges"][0]["target"] = "missing"
        app = create_app(authenticate=None if failure == "auth" else auth, knowledge=knowledge,
                         graph=None if failure == "adapter" else knowledge)
        async with app.router.lifespan_context(app):
            result = await get_graph(app, "other-thread" if failure == "thread" else "synthetic-thread")
            assert result.status == status
            assert b"synthetic-source-ams" not in result.body
            assert b"Thanos" not in result.body
    asyncio.run(scenario())
