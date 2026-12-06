import { expect, it } from "vitest";
import { presentationGraph } from "../graph/presentation";
import type { GraphFixture } from "../graph/types";

it("places connected lower records in bounded rows without moving anchors or unrelated records", () => {
  const nodes: GraphFixture["nodes"] = [
    { id: "project-ams", kind: "project", label: "AMS", summary: "" },
    ...Array.from({ length: 7 }, (_, i) => ({ id: `r${i}`, kind: "document" as const, label: `기록 ${i}`, summary: "" })),
    { id: "other", kind: "topic", label: "별도", summary: "", x: 15, y: 20 },
  ];
  const fixture: GraphFixture = { nodes, edges: Array.from({ length: 6 }, (_, i) => ({ id: `e${i}`, source: `r${i}`, target: `r${i + 1}`, type: "describes", label: "" })) };
  const before = structuredClone(fixture);
  const graph = presentationGraph(fixture, "r0");
  const anchors = presentationGraph({ nodes: [nodes[0]], edges: [] }, "r0").nodes;
  for (const node of anchors) expect(graph.nodes.find(item => item.id === node.id)).toEqual(node);
  expect(graph.nodes.find(node => node.id === "other")).toEqual(nodes.at(-1));
  const lower = graph.nodes.filter(node => /^r\d/.test(node.id));
  expect(new Set(lower.map(node => `${node.x},${node.y}`)).size).toBe(7);
  const facet = graph.nodes.find(node => node.id === "view:facet:technology")!;
  expect(graph.nodes.find(node => node.id === "r0")!.x! * 1.5).toBe(facet.x! * 1.5 + 80);
  for (const node of lower) {
    expect(node.x! * 1.5).toBeGreaterThanOrEqual(270);
    expect(node.x! * 1.5).toBeLessThanOrEqual(830);
    expect(node.y).toBeGreaterThanOrEqual(960);
  }
  expect(fixture).toEqual(before);
});
