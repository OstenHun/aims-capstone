import { describe, expect, it } from "vitest";

import { parseAgentEvent } from "@/lib/protocol";

function commandEvent() {
  return {
    protocol_version: "aims.agent.v1",
    run_id: "00000000-0000-4000-8000-000000000001",
    seq: 2,
    type: "graph.command",
    graph_generation: "aims-demo-2026-08-18",
    timestamp: "2026-08-19T05:00:00.000Z",
    payload: {
      command_id: "00000000-0000-4000-8000-000000000002",
      op: "focus_subgraph",
      targets: {
        node_ids: ["project-ams", "technology-thanos"],
        edge_ids: ["ams-decision"],
      },
      relation_types: ["SELECTED_TECHNOLOGY"],
      view: { fit: "targets", padding_px: 48 },
      emphasis: { dim_others: true, hide_unrelated_edges: true },
      transition: { duration_ms: 600 },
      fallback: "show_overview",
    },
  };
}

describe("canonical protocol parser", () => {
  it("accepts the strict focus_subgraph envelope", () => {
    expect(parseAgentEvent(commandEvent())).toMatchObject({
      type: "graph.command",
      graph_generation: "aims-demo-2026-08-18",
      payload: { targets: { edge_ids: ["ams-decision"] } },
    });
  });

  it("rejects extra fields", () => {
    expect(() => parseAgentEvent({ ...commandEvent(), primary_node_id: "technology-thanos" }))
      .toThrow(/unsupported fields/);
  });

  it("rejects duplicate IDs and non-string graph generations", () => {
    const duplicate = commandEvent();
    duplicate.payload.targets.node_ids = ["project-ams", "project-ams"];
    expect(() => parseAgentEvent(duplicate)).toThrow(/duplicates/);
    expect(() => parseAgentEvent({ ...commandEvent(), graph_generation: 1 }))
      .toThrow(/non-empty string/);
  });

  it("requires at least one anchor node for focus_subgraph", () => {
    const edgeOnly = commandEvent();
    edgeOnly.payload.targets.node_ids = [];
    expect(() => parseAgentEvent(edgeOnly)).toThrow(/between 1 and 50/);
  });

  it("requires answer.delta to use message_id and text", () => {
    const base = commandEvent();
    expect(() => parseAgentEvent({
      ...base,
      type: "answer.delta",
      payload: { message_id: "m1", delta: "wrong field" },
    })).toThrow(/unsupported fields/);
  });

  it("validates non-delta payloads and backend string bounds", () => {
    const base = commandEvent();
    expect(() => parseAgentEvent({
      ...base,
      type: "run.started",
      payload: { thread_id: "thread:test", extra: true },
    })).toThrow(/unsupported fields/);
    expect(() => parseAgentEvent({
      ...base,
      type: "run.error",
      payload: { code: "unknown", message: "failed", retryable: false },
    })).toThrow(/error code/);
    expect(() => parseAgentEvent({
      ...base,
      type: "answer.delta",
      payload: { message_id: "bad id", text: "x" },
    })).toThrow(/canonical identifier/);
    expect(() => parseAgentEvent({
      ...base,
      type: "answer.delta",
      payload: { message_id: "message:1", text: "x".repeat(1_001) },
    })).toThrow(/between 1 and 1000/);
    expect(() => parseAgentEvent({
      ...base,
      type: "answer.delta",
      payload: { message_id: "message:1", text: "😀".repeat(1_000) },
    })).not.toThrow();
  });
});
