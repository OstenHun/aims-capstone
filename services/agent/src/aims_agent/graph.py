"""Authenticated synthetic graph snapshot; citations retain their source identity."""
from typing import Literal, Protocol

from pydantic import Field, model_validator

from .models import Citation, GraphTarget, Identifier, Model


class GraphNode(Model):
    id: Identifier
    label: str = Field(min_length=1, max_length=100)
    # facet: one of a development project's six common items; point: a sub-item the node builder wrote.
    kind: Literal["project", "decision", "rationale", "document", "technology", "topic", "facet", "point"]
    summary: str = Field(min_length=1, max_length=300)
    x: int = Field(ge=-10000, le=10000)
    y: int = Field(ge=-10000, le=10000)


class GraphEdge(Model):
    id: Identifier
    source: Identifier
    target: Identifier
    type: Identifier
    label: str = Field(min_length=1, max_length=100)


class CitationBinding(Model):
    citation: Citation
    targets: list[GraphTarget] = Field(min_length=1, max_length=20)


class GraphSnapshot(Model):
    protocol_version: Literal["aims.graph.synthetic.v0"] = "aims.graph.synthetic.v0"
    dataset_id: Identifier
    generation: Identifier
    nodes: list[GraphNode] = Field(min_length=1, max_length=100)
    edges: list[GraphEdge] = Field(max_length=200)
    bindings: list[CitationBinding] = Field(max_length=100)
    example_question: str = Field(min_length=1, max_length=1000)
    context_question: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def linked(self):
        nodes = {node.id for node in self.nodes}
        edges = {edge.id for edge in self.edges}
        if len(nodes | edges) != len(self.nodes) + len(self.edges):
            raise ValueError("Duplicate graph identity")
        if any(edge.source not in nodes or edge.target not in nodes for edge in self.edges):
            raise ValueError("Missing endpoint")
        if len({b.citation.evidence_id for b in self.bindings}) != len(self.bindings):
            raise ValueError("Duplicate evidence binding")
        for binding in self.bindings:
            targets = {(target.kind, target.id) for target in binding.targets}
            if len(targets) != len(binding.targets) or any(
                target.id not in (nodes if target.kind == "node" else edges) for target in binding.targets
            ):
                raise ValueError("Invalid citation target")
        return self


class GraphPort(Protocol):
    async def graph_snapshot(self, identity) -> GraphSnapshot: ...
