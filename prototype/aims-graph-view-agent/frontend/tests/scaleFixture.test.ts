import { describe, expect, it } from "vitest";

import { generateScaleFixture, SCALE_TIERS } from "@/graph/scaleFixture";

describe("deterministic scale fixtures", () => {
  it.each(SCALE_TIERS)("creates $label", ({ nodes, edges }) => {
    const fixture = generateScaleFixture(nodes, edges);
    expect(fixture.nodes).toHaveLength(nodes);
    expect(fixture.edges).toHaveLength(edges);
    expect(new Set(fixture.nodes.map((node) => node.id)).size).toBe(nodes);
    expect(new Set(fixture.edges.map((edge) => edge.id)).size).toBe(edges);
  });

  it("is reproducible for a fixed seed", () => {
    expect(generateScaleFixture(50, 150, 42)).toEqual(generateScaleFixture(50, 150, 42));
    expect(generateScaleFixture(50, 150, 42)).not.toEqual(generateScaleFixture(50, 150, 43));
  });
});
