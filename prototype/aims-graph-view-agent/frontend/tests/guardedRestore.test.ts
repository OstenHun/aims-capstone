import { describe, expect, it, vi } from "vitest";
import type { GraphAdapter, GraphTransitionOptions } from "@/graph/types";
import { guardedRestoreGraph } from "@/lib/guardedRestore";

describe("restore cancellation", () => {
  it.each(["filter", "viewport"])("stops after stale %s completion", async stage => {
    let release!: () => void;
    const delayed = new Promise<void>(resolve => { release = resolve; });
    let current = true;
    const viewport = vi.fn(() => stage === "viewport" ? delayed : Promise.resolve());
    const highlight = vi.fn();
    const adapter = { filterRelations: vi.fn(() => stage === "filter" ? delayed : Promise.resolve()), setViewport: viewport, highlight } as unknown as GraphAdapter;
    const running = guardedRestoreGraph({ adapter, isCurrent: () => current, relationTypes: [], viewport: { zoom: 1, x: 10, y: 20 }, targets: { nodes: ["n"], edges: [] }, options: () => ({}) as GraphTransitionOptions });
    await Promise.resolve();
    current = false;
    release();
    expect(await running).toBe(false);
    expect(highlight).not.toHaveBeenCalled();
    if (stage === "filter") expect(viewport).not.toHaveBeenCalled();
  });
});
