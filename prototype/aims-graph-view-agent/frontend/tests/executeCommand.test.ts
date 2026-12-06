import { describe, expect, it, vi } from "vitest";

import { executeFocusSubgraphCommand } from "@/graph/executeCommand";
import type { FocusSubgraphCommand, GraphAdapter, GraphTransitionOptions } from "@/graph/types";

function result(options: GraphTransitionOptions, missingNodeIds: string[] = []) {
  return { commandId: options.commandId, status: "completed" as const, missingNodeIds, missingEdgeIds: [] };
}

function adapter(
  missingAll = false,
  resetFails = false,
): GraphAdapter & { testCalls: string[] } {
  const testCalls: string[] = [];
  return {
    renderer: "cytoscape",
    cancel: vi.fn(),
    filterRelations: vi.fn(async (_ids, options) => { testCalls.push("filterRelations"); return result(options); }),
    highlight: vi.fn(async (_nodes, _edges, options) => { testCalls.push("highlight"); return result(options); }),
    dimUnrelated: vi.fn(async (_nodes, _edges, _enabled, _hide, options) => { testCalls.push("dimUnrelated"); return result(options); }),
    focus: vi.fn(async (nodes, options) => {
      testCalls.push("focus");
      return missingAll
        ? { ...result(options, nodes), status: "failed" as const }
        : result(options);
    }),
    fit: vi.fn(async (options) => result(options)),
    reset: vi.fn(async (options) =>
      resetFails
        ? { ...result(options), status: "failed" as const, message: "reset failed" }
        : result(options),
    ),
    testCalls,
  };
}

const command: FocusSubgraphCommand = {
  command_id: "00000000-0000-4000-8000-000000000002",
  op: "focus_subgraph",
  targets: { node_ids: ["missing-node"], edge_ids: [] },
  relation_types: ["HAS_DECISION"],
  view: { fit: "targets", padding_px: 48 },
  emphasis: { dim_others: true, hide_unrelated_edges: true },
  transition: { duration_ms: 600 },
  fallback: "show_overview",
};

describe("executeFocusSubgraphCommand", () => {
  it("applies operations in canonical order", async () => {
    const graph = adapter();
    await executeFocusSubgraphCommand(graph, command, false);
    expect(graph.testCalls).toEqual(["filterRelations", "highlight", "dimUnrelated", "focus"]);
    expect(graph.cancel).toHaveBeenCalledWith("superseded");
  });

  it("resets to overview when every target is missing", async () => {
    const graph = adapter(true);
    const outcome = await executeFocusSubgraphCommand(graph, command, true);
    expect(graph.reset).toHaveBeenCalledOnce();
    expect(outcome.message).toMatch(/전체 그래프/);
  });

  it("preserves a failed overview reset", async () => {
    const graph = adapter(true, true);
    const outcome = await executeFocusSubgraphCommand(graph, command, true);
    expect(outcome.status).toBe("failed");
    expect(outcome.message).toBe("reset failed");
    expect(outcome.missingNodeIds).toEqual(["missing-node"]);
  });

  it("does not reset after a cancelled missing-target focus", async () => {
    const graph = adapter(true);
    vi.mocked(graph.focus).mockResolvedValue({
      commandId: command.command_id,
      status: "cancelled",
      missingNodeIds: command.targets.node_ids,
      missingEdgeIds: [],
      message: "cancelled",
    });

    const outcome = await executeFocusSubgraphCommand(graph, command, true);
    expect(graph.reset).not.toHaveBeenCalled();
    expect(outcome.status).toBe("cancelled");
    expect(outcome.message).toBe("cancelled");
  });

  it("stops subsequent mutations when user interaction cancels during an await", async () => {
    const graph = adapter();
    let allowed = true;
    let release!: () => void;
    vi.mocked(graph.filterRelations).mockImplementation(async (_ids, options) => {
      await new Promise<void>((resolve) => { release = resolve; });
      return result(options);
    });
    const pending = executeFocusSubgraphCommand(graph, command, false, () => allowed);
    allowed = false;
    release();
    const outcome = await pending;
    expect(outcome.status).toBe("cancelled");
    expect(graph.highlight).not.toHaveBeenCalled();
    expect(graph.dimUnrelated).not.toHaveBeenCalled();
    expect(graph.focus).not.toHaveBeenCalled();
  });
});
