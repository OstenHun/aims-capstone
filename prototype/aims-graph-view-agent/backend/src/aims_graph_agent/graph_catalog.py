"""Small deterministic graph fixture and semantic ID validation boundary."""

from __future__ import annotations

from dataclasses import dataclass

from .schemas import GraphCommandPayload, RunRequest


ACTIVE_GRAPH_GENERATION = "aims-demo-2026-08-18"

THANOS_NODE_IDS = frozenset(
    {
        "project-ams",
        "decision-metrics-retention",
        "technology-thanos",
        "rationale-long-term-retention",
        "document-ams-final-report",
    }
)
THANOS_EDGE_IDS = frozenset(
    {
        "ams-decision",
        "decision-thanos",
        "thanos-rationale",
        "rationale-document",
    }
)
THANOS_RELATION_TYPES = frozenset(
    {
        "HAS_DECISION",
        "SELECTED_TECHNOLOGY",
        "EXPLAINED_BY",
        "DOCUMENTED_IN",
    }
)


@dataclass(frozen=True, slots=True)
class GraphSnapshot:
    generation: str
    node_ids: frozenset[str]
    edge_ids: frozenset[str]
    relation_types: frozenset[str]


class GraphCatalog:
    """Validates syntax-independent graph semantics against immutable snapshots."""

    def __init__(self, snapshots: tuple[GraphSnapshot, ...]) -> None:
        self._snapshots = {snapshot.generation: snapshot for snapshot in snapshots}

    def context_issue(self, request: RunRequest) -> str | None:
        snapshot = self._snapshots.get(request.graph_generation)
        if snapshot is None:
            return "unknown_graph_generation"

        visible = request.visible_graph
        if visible is None:
            return None
        if not set(visible.node_ids).issubset(snapshot.node_ids):
            return "unknown_visible_node"
        if not set(visible.edge_ids).issubset(snapshot.edge_ids):
            return "unknown_visible_edge"
        if not set(visible.relation_types).issubset(snapshot.relation_types):
            return "unknown_visible_relation"
        return None

    def command_issue(
        self,
        graph_generation: str,
        command: GraphCommandPayload,
    ) -> str | None:
        snapshot = self._snapshots.get(graph_generation)
        if snapshot is None:
            return "unknown_graph_generation"
        if not set(command.targets.node_ids).issubset(snapshot.node_ids):
            return "unknown_command_node"
        if not set(command.targets.edge_ids).issubset(snapshot.edge_ids):
            return "unknown_command_edge"
        if not set(command.relation_types).issubset(snapshot.relation_types):
            return "unknown_command_relation"
        return None


DEFAULT_GRAPH_CATALOG = GraphCatalog(
    snapshots=(
        GraphSnapshot(
            generation=ACTIVE_GRAPH_GENERATION,
            node_ids=THANOS_NODE_IDS,
            edge_ids=THANOS_EDGE_IDS,
            relation_types=THANOS_RELATION_TYPES,
        ),
    )
)
