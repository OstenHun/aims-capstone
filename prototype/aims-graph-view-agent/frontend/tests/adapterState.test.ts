import { describe, expect, it } from "vitest";

import { emphasisElementStates } from "@/graph/adapters/shared";
import { AIMS_GRAPH_FIXTURE } from "@/graph/fixture";

describe("G6 emphasis state composition", () => {
  it("keeps targets highlighted while dimming unrelated elements", () => {
    const state = emphasisElementStates(
      AIMS_GRAPH_FIXTURE,
      ["project-ams", "decision-metrics-retention"],
      ["ams-decision"],
      true,
    );
    expect(state["project-ams"]).toEqual(["highlighted"]);
    expect(state["ams-decision"]).toEqual(["highlighted"]);
    expect(state["market-research"]).toEqual(["dimmed"]);
    expect(state["market-cytoscape"]).toEqual(["dimmed"]);
  });
});
