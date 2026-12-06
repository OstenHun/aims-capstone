import { describe, expect, it } from "vitest";

import fixturePack from "../../fixtures/graph-view-poc-v1.json";
import {
  ACTIVE_GRAPH_GENERATION,
  AIMS_GRAPH_FIXTURE,
  RELATION_TYPES,
} from "@/graph/fixture";

function sortedIds(items: ReadonlyArray<{ id: string }>): string[] {
  return items.map((item) => item.id).sort();
}

function expectMatchingGraph(graph: typeof fixturePack.graph) {
  const byId = <T extends { id: string }>(items: T[]) =>
    [...items].sort((a, b) => a.id.localeCompare(b.id));
  expect(byId(graph.nodes)).toEqual(byId(AIMS_GRAPH_FIXTURE.nodes));
  expect(byId(graph.edges)).toEqual(byId(AIMS_GRAPH_FIXTURE.edges));
}

describe("AIMS-14 synthetic fixture pack", () => {
  it("matches the current frontend graph fixture", () => {
    expect(fixturePack.synthetic_only).toBe(true);
    expect(fixturePack.graph_generation).toBe(ACTIVE_GRAPH_GENERATION);
    expectMatchingGraph(fixturePack.graph);
  });

  it("detects an edge rewired to another existing node", () => {
    const graph = structuredClone(fixturePack.graph);
    graph.edges[0].target = "cytoscape";
    expect(() => expectMatchingGraph(graph)).toThrow();
  });

  it("detects changed node meaning even when IDs match", () => {
    const graph = structuredClone(fixturePack.graph);
    graph.nodes[0].summary = "Different synthetic meaning";
    expect(() => expectMatchingGraph(graph)).toThrow();
  });

  it("keeps the relation filter vocabulary aligned", () => {
    const fixtureRelationTypes = Array.from(
      new Set(fixturePack.graph.edges.map((edge) => edge.type)),
    ).sort();

    expect(fixtureRelationTypes).toEqual(RELATION_TYPES);
  });

  it("contains one candidate for every SRS acceptance scenario", () => {
    const expectedIds = Array.from(
      { length: 18 },
      (_, index) => `SRS-AC-${String(index + 1).padStart(2, "0")}`,
    );

    expect(sortedIds(fixturePack.scenarios)).toEqual(expectedIds);
  });
});
