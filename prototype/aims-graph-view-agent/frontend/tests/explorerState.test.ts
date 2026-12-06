import { describe, expect, it } from "vitest";
import { AIMS_GRAPH_FIXTURE } from "@/graph/fixture";
import { evidenceLabel, graphSearchMatches, isMatchingEvidence, relationDisplay, selectionTargets, visibleEdges } from "@/lib/explorerState";
describe("exploration evidence and visibility", () => {
  it("distinguishes editorial links, statements and node excerpt references", () => {
    expect(evidenceLabel("curated_topic_index", "edge")).toContain("원문 명시 관계 아님");
    expect(evidenceLabel("explicit_source_statement", "edge")).toBe("원문 명시 관계");
    expect(evidenceLabel(undefined, "edge")).toBe("관계 근거 유형 미확인");
    expect(evidenceLabel(undefined, "node")).toBe("원문 발췌 연결");
  });
  it("uses the same explicit relation set, including no relations", () => {
    expect(visibleEdges(AIMS_GRAPH_FIXTURE, ["SELECTED_TECHNOLOGY", "DOCUMENTED_IN"]).map(e => e.id)).toEqual(["decision-thanos", "rationale-document"]);
    expect(visibleEdges(AIMS_GRAPH_FIXTURE, [])).toEqual([]);
    expect(visibleEdges(AIMS_GRAPH_FIXTURE, ["DOCUMENTED_IN"], ["decision-thanos"])).toEqual([]);
  });
  it("selects only existing endpoints and does not substitute missing IDs", () => {
    expect(selectionTargets(AIMS_GRAPH_FIXTURE, { kind: "edge", id: "decision-thanos" })).toEqual({nodes: ["decision-metrics-retention", "technology-thanos"], edges: ["decision-thanos"]});
    expect(selectionTargets(AIMS_GRAPH_FIXTURE, { kind: "edge", id: "missing" })).toBeNull();
  });
  it("rejects mismatched source, excerpt, version, dataset or generation", () => {
    const ref = { source_id: "s", excerpt_id: "e", source_version: "v" };
    const dataset = { dataset_id: "d", graph_generation: "g" };
    const valid = { ...ref, ...dataset };
    expect(isMatchingEvidence(ref, valid, dataset)).toBe(true);
    for (const key of Object.keys(valid)) expect(isMatchingEvidence(ref, {...valid, [key]: "wrong"}, dataset)).toBe(false);
  });
  it("finds Korean labels and endpoint names without requiring internal IDs", () => {
    expect(graphSearchMatches(AIMS_GRAPH_FIXTURE, "Thanos").edges.map(edge => edge.id)).toContain("decision-thanos");
    expect(graphSearchMatches(AIMS_GRAPH_FIXTURE, "장기 보존").edges.map(edge => edge.id)).toContain("rationale-document");
    expect(graphSearchMatches(AIMS_GRAPH_FIXTURE, "없는 항목")).toEqual({ nodes: [], edges: [] });
  });
  it("uses the relation explanation as the primary filter label", () => {
    expect(relationDisplay(AIMS_GRAPH_FIXTURE, "SELECTED_TECHNOLOGY")).toEqual({ label: "선택 기술", count: 1 });
  });
});
