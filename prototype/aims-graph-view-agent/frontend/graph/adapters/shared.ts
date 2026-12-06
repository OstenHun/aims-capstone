import type {
  GraphCommandResult,
  GraphTransitionOptions,
  NodeKind,
  RendererKind,
} from "@/graph/types";

export const NODE_COLORS: Record<NodeKind, string> = {
  project: "#38bdf8",
  decision: "#a78bfa",
  technology: "#22c55e",
  rationale: "#f59e0b",
  document: "#fb7185",
  topic: "#94a3b8",
};

export const EXPLORER_NODE_COLORS: Record<NodeKind, string> = {
  project: "#1572b8",
  decision: "#7056c7",
  technology: "#16805d",
  rationale: "#c67a08",
  document: "#d45169",
  topic: "#64748b",
};

export interface GraphRendererProps {
  fixture: import("@/graph/types").GraphFixture;
  appearance?: "dark" | "light";
  presentation?: "network" | "diagram";
  nodeShape?: "circle" | "card" | "selected-card";
  expandedNodeId?: string | null;
  onReady?: (renderer: RendererKind) => void;
  onVisualChange?: (commandId: string) => void;
  onSelect?: (selection: import("@/graph/types").GraphSelection) => void;
  onViewportChange?: (viewport: import("@/graph/types").GraphViewport) => void;
}

export function adapterResult(
  options: GraphTransitionOptions,
  status: GraphCommandResult["status"] = "completed",
  missingNodeIds: string[] = [],
  missingEdgeIds: string[] = [],
  message?: string,
): GraphCommandResult {
  return {
    commandId: options.commandId,
    status,
    missingNodeIds,
    missingEdgeIds,
    ...(message ? { message } : {}),
  };
}

export function relatedEdgeIds(
  fixture: import("@/graph/types").GraphFixture,
  nodeIds: string[],
  explicitEdgeIds: string[],
) {
  const nodes = new Set(nodeIds);
  const edges = new Set(explicitEdgeIds);
  for (const edge of fixture.edges) {
    if (nodes.has(edge.source) && nodes.has(edge.target)) {
      edges.add(edge.id);
    }
  }
  return edges;
}

export function emphasisElementStates(
  fixture: import("@/graph/types").GraphFixture,
  nodeIds: string[],
  edgeIds: string[],
  enabled: boolean,
): Record<string, string[]> {
  const keepNodes = new Set(nodeIds);
  const keepEdges = relatedEdgeIds(fixture, nodeIds, edgeIds);
  const state: Record<string, string[]> = {};
  for (const node of fixture.nodes) {
    state[node.id] = keepNodes.has(node.id)
      ? ["highlighted"]
      : enabled
        ? ["dimmed"]
        : [];
  }
  for (const edge of fixture.edges) {
    state[edge.id] = keepEdges.has(edge.id)
      ? ["highlighted"]
      : enabled
        ? ["dimmed"]
        : [];
  }
  return state;
}
