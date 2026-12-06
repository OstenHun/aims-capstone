import { describe, expect, it, vi } from "vitest";
import graphWire from "./graph-wire.json";
import { answerMatchesSnapshot, citationTargets, parseSnapshot } from "../graph/snapshot";
import { loadGraph } from "../lib/graph";
import { transport } from "../lib/transport";
import type { Answer } from "../lib/protocol";

const wire = () => structuredClone(graphWire.snapshot);
const snapshot = () => parseSnapshot(wire());

describe("shared graph contract", () => {
  it("accepts Python Unicode code-point limits rather than UTF-16 length", () => {
    const value = wire(); value.nodes[0].label = "😀".repeat(100);
    expect(parseSnapshot(value).nodes[0].label).toBe(value.nodes[0].label);
    value.nodes[0].label += "😀"; expect(() => parseSnapshot(value)).toThrow();
  });
  it("checks generation and known bindings while allowing document-only answers", () => {
    const graph = snapshot();
    const answer = { generation: graph.generation, citations: [graph.bindings[0].citation] } as Answer;
    expect(answerMatchesSnapshot(graph, answer)).toBe(true);
    expect(answerMatchesSnapshot(graph, { ...answer, generation: "old" })).toBe(false);
    const altered = structuredClone(answer); altered.citations[0].source_version = "other";
    expect(answerMatchesSnapshot(graph, altered)).toBe(false);
    altered.citations[0].evidence_id = "unmapped-document-only";
    expect(answerMatchesSnapshot(graph, altered)).toBe(true);
    const context = { kind: "node" as const, id: "technology-thanos", dataset_id: graph.dataset_id, generation: graph.generation };
    expect(answerMatchesSnapshot(graph, answer, context)).toBe(true);
    expect(answerMatchesSnapshot(graph, altered, context)).toBe(false);
    expect(answerMatchesSnapshot(graph, answer, { ...context, dataset_id: "other" })).toBe(false);
    expect(answerMatchesSnapshot(graph, answer, { ...context, id: "topic-rag" })).toBe(false);
  });
  it("accepts the canonical fixture and matches the full provenance tuple", () => {
    const graph = snapshot(); const citation = graph.bindings[0].citation;
    const answer = { generation: graph.generation } as Answer;
    expect(citationTargets(graph, answer, citation)).toEqual(graph.bindings[0].targets);
    expect(citationTargets(graph, { ...answer, generation: "old" }, citation)).toEqual([]);
    expect(citationTargets(undefined, answer, citation)).toEqual([]);
  });
  it.each(["evidence_id", "source_id", "source_version", "block_id", "start", "end"])("does not infer a link from a partial match: %s", field => {
    const graph = snapshot(); const citation = structuredClone(graph.bindings[0].citation);
    if (field === "start" || field === "end") citation.locator[field] += 1;
    else if (field === "block_id") citation.locator.block_id = "other";
    else citation[field as "evidence_id" | "source_id" | "source_version"] = "other";
    expect(citationTargets(graph, { generation: graph.generation } as Answer, citation)).toEqual([]);
  });
  it.each(["extra", "node", "endpoint", "target", "duplicate", "locator", "nan", "version"])("rejects malformed snapshots: %s", fault => {
    const value = wire();
    if (fault === "extra") Object.assign(value, { token: "secret" });
    if (fault === "node") value.nodes[1].id = value.nodes[0].id;
    if (fault === "endpoint") value.edges[0].source = "missing";
    if (fault === "target") value.bindings[0].targets[0].id = "missing";
    if (fault === "duplicate") value.bindings.push(value.bindings[0]);
    if (fault === "locator") value.bindings[0].citation.locator.end = 0;
    if (fault === "nan") value.nodes[0].x = NaN;
    if (fault === "version") value.protocol_version = "aims.graph.v1";
    expect(() => parseSnapshot(value)).toThrow();
  });
  it("fetches authenticated no-store JSON and sends only server references as context", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(Response.json(wire()));
    expect(await loadGraph(new AbortController().signal, fetcher)).toEqual(snapshot());
    expect(fetcher.mock.calls[0][1]).toMatchObject({ credentials: "same-origin", redirect: "error", cache: "no-store" });
    const context = { kind: "node" as const, id: "technology-thanos", dataset_id: "synthetic-ams", generation: "synthetic-generation-1" };
    fetcher.mockResolvedValue(new Response());
    await transport(fetcher).start("question", new AbortController().signal, context);
    expect(JSON.parse(fetcher.mock.calls[1][1]!.body as string).graph_context).toEqual(context);
  });
  it.each([401, 404, 503])("does not fall back to a local graph on HTTP %s", async status => {
    await expect(loadGraph(new AbortController().signal, vi.fn().mockResolvedValue(new Response("private", { status })))).rejects.toThrow();
  });
  it("bounds graph bytes and rejects malformed UTF-8", async () => {
    for (const body of ["x".repeat(131073), new Uint8Array([0xff])]) {
      const fetcher = vi.fn().mockResolvedValue(new Response(body, { headers: { "Content-Type": "application/json" } }));
      await expect(loadGraph(new AbortController().signal, fetcher)).rejects.toThrow();
    }
  });
});
