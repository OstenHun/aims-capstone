import { describe, expect, it } from "vitest";
import pack from "../../agent/src/aims_agent/fixtures/synthetic.json";
import type { GraphFixture } from "../graph/types";
const EXAMPLE_GRAPH = pack.graph as GraphFixture;
const RELATION_TYPES = Array.from(new Set(EXAMPLE_GRAPH.edges.map(edge => edge.type)));
import { searchGraph, visibleSelection } from "../graph/exploration";
import { diagramCardImage } from "../graph/diagramStyle";

describe("local graph exploration", () => {
  it("searches labels and summaries without modifying the map", () => {
    const before = structuredClone(EXAMPLE_GRAPH);
    const found = searchGraph(EXAMPLE_GRAPH, "  PROMETHEUS  ", RELATION_TYPES);
    expect(found.nodes.map(node => node.id)).toContain("technology-thanos");
    expect(EXAMPLE_GRAPH).toEqual(before);
  });
  it("finds relationships by endpoint and machine type", () => {
    expect(searchGraph(EXAMPLE_GRAPH, "Thanos", RELATION_TYPES).edges.map(edge => edge.id)).toEqual(["decision-thanos", "thanos-rationale"]);
    expect(searchGraph(EXAMPLE_GRAPH, "documented_in", RELATION_TYPES).edges.map(edge => edge.id)).toEqual(["rationale-document"]);
  });
  it("does not offer hidden relationships but keeps every node searchable", () => {
    const found = searchGraph(EXAMPLE_GRAPH, "", []);
    expect(found.edges).toEqual([]);
    expect(found.nodes).toHaveLength(EXAMPLE_GRAPH.nodes.length);
  });
  it("handles no results", () => {
    expect(searchGraph(EXAMPLE_GRAPH, "not-a-graph-item", RELATION_TYPES)).toEqual({ nodes: [], edges: [] });
  });
  it("clears a selected relationship when its filter is removed", () => {
    expect(visibleSelection(EXAMPLE_GRAPH, { kind: "edge", id: "decision-thanos" }, [])).toBeNull();
  });
  it("preserves node selection when filtering relationships", () => {
    const selection = { kind: "node" as const, id: "technology-thanos" };
    expect(visibleSelection(EXAMPLE_GRAPH, selection, [])).toEqual(selection);
  });
  it("rejects stale selections", () => {
    expect(visibleSelection(EXAMPLE_GRAPH, { kind: "node", id: "missing" }, RELATION_TYPES)).toBeNull();
    expect(visibleSelection(EXAMPLE_GRAPH, null, RELATION_TYPES)).toBeNull();
  });
  it("keeps dynamic text escaped inside selected-card SVGs", () => {
    const image = decodeURIComponent(diagramCardImage({ ...EXAMPLE_GRAPH.nodes[0], label: '<img "x">', summary: 'a & b' }, "dark"));
    expect(image).toContain("&lt;img &quot;x&quot;&gt;");
    expect(image).toContain("a &amp; b");
    expect(image).not.toContain('<img "x">');
  });
});
