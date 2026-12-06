"""Server auth context, KnowledgePort, and an offline synthetic adapter."""
from copy import deepcopy
import asyncio
import json
from dataclasses import dataclass
from hashlib import sha256
from importlib.resources import files
from typing import Literal, Protocol

from .graph import GraphSnapshot
from .models import Citation, Evidence, GraphContext, Source


@dataclass
class AuthContext:
    """Internal server context; constructing this is not user authentication."""
    principal: str
    thread_ids: frozenset[str]
    policy_revision: str = "synthetic-policy-v1"
    active: bool = True
    # Audience groups whose Notion documents this member may read (member gateway only).
    audience: frozenset[str] = frozenset()

    def allows(self, thread_id: str) -> bool:
        return self.active and bool(self.principal) and thread_id in self.thread_ids


class KnowledgeFailure(Exception):
    """An unavailable dependency; private error details never enter events."""

    def __init__(self, code: Literal["dependency_unavailable", "invalid_provenance"] = "dependency_unavailable"):
        self.code = code


class KnowledgePort(Protocol):
    async def retrieve(self, question: str, identity: AuthContext, context: GraphContext | None = None) -> dict: ...

    async def resolve(self, evidence: Evidence, identity: AuthContext) -> Source: ...


class FakeKnowledge:
    def __init__(self):
        self._pack = json.loads(files("aims_agent").joinpath("fixtures/synthetic.json").read_text(encoding="utf-8"))
        self.calls = 0

    def source_revision(self) -> str:
        """Fingerprint the actual local corpus used by retrieve/resolve, including injected test fixtures."""
        original = files("aims_agent").joinpath("fixtures/synthetic.json").read_bytes()
        if self._pack == json.loads(original):
            return sha256(original).hexdigest()
        corpus = json.dumps(self._pack, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return sha256(corpus.encode()).hexdigest()

    async def graph_snapshot(self, identity: AuthContext) -> GraphSnapshot:
        if not identity.active or identity.policy_revision != self._pack["bundle"]["policy_revision"]:
            raise KnowledgeFailure()
        bindings = []
        for entry in self._pack["graph_evidence"]:
            evidence = Evidence.model_validate(entry["evidence"])
            source = await self.resolve(evidence, identity)
            if ((source.source_id, source.source_version, source.block_id) != (
                    evidence.source_id, evidence.source_version, evidence.locator.block_id)
                    or source.generation != evidence.generation or evidence.generation != self._pack["graph"]["generation"]
                    or evidence.locator.end > len(source.text)
                    or source.text[evidence.locator.start:evidence.locator.end] != evidence.excerpt):
                raise KnowledgeFailure("invalid_provenance")
            bindings.append({"citation": Citation(evidence_id=evidence.evidence_id,
                source_id=evidence.source_id, source_version=evidence.source_version,
                locator=evidence.locator), "targets": entry["targets"]})
        return GraphSnapshot.model_validate({**self._pack["graph"], "bindings": bindings})

    async def retrieve(self, question: str, identity: AuthContext, context: GraphContext | None = None) -> dict:
        await asyncio.sleep(0)
        self.calls += 1
        if not identity.active:
            raise KnowledgeFailure()
        bundle = self._pack["bundle"]
        # Copy the pack for each run: one consumer cannot corrupt later answers.
        result = deepcopy(bundle)
        if context is not None or any(question in entry["questions"] for entry in self._pack["graph_evidence"]):
            snapshot = await self.graph_snapshot(identity)
            if context is not None:
                targets = snapshot.nodes if context.kind == "node" else snapshot.edges
                if (context.dataset_id != snapshot.dataset_id or context.generation != snapshot.generation
                        or not any(target.id == context.id for target in targets)):
                    raise KnowledgeFailure("invalid_provenance")
            result["bundle_id"] = "synthetic-bundle-ams-1"
            result["generation"] = snapshot.generation
            result["evidence"] = [deepcopy(entry["evidence"]) for entry in self._pack["graph_evidence"]
                if (question in entry["questions"] or context is not None and question == snapshot.context_question)
                and (context is None or {"kind": context.kind, "id": context.id} in entry["targets"])]
            return result
        if question not in self._pack["questions"]:
            result["bundle_id"] = "synthetic-bundle-empty-1"
            result["evidence"] = []
        return result

    async def resolve(self, evidence: Evidence, identity: AuthContext) -> Source:
        await asyncio.sleep(0)
        self.calls += 1
        if not identity.active:
            raise KnowledgeFailure()
        for raw in self._pack["sources"]:
            if (raw["source_id"], raw["source_version"], raw["block_id"]) == (
                evidence.source_id, evidence.source_version, evidence.locator.block_id
            ):
                return Source.model_validate(raw)
        raise KnowledgeFailure("invalid_provenance")
