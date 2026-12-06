import { describe, expect, it } from "vitest";

import { initialRunState, runReducer } from "@/graph/runState";
import { parseAgentEvent } from "@/lib/protocol";

const generation = "aims-demo-2026-08-18";
const runId = "00000000-0000-4000-8000-000000000001";

function event(seq: number, type: string, payload: unknown = {}) {
  return parseAgentEvent({
    protocol_version: "aims.agent.v1",
    run_id: runId,
    seq,
    type,
    graph_generation: generation,
    timestamp: `2026-08-19T05:00:${String(seq).padStart(2, "0")}.000Z`,
    payload,
  });
}

describe("runReducer", () => {
  it("accumulates canonical answer events in sequence", () => {
    let state = runReducer(initialRunState(generation), { type: "submit", graphGeneration: generation });
    state = runReducer(state, { type: "event", event: event(1, "run.started", { thread_id: "thread:test" }) });
    state = runReducer(state, { type: "event", event: event(2, "graph.noop", { reason: "unsupported_question", fallback: "show_overview" }) });
    expect(state.latestGraphNoopSeq).toBe(2);
    expect(state.latestGraphNoop).toEqual({ reason: "unsupported_question", fallback: "show_overview" });
    state = runReducer(state, { type: "event", event: event(3, "answer.started", { message_id: "m1" }) });
    state = runReducer(state, { type: "event", event: event(4, "answer.delta", { message_id: "m1", text: "Thanos" }) });
    state = runReducer(state, { type: "event", event: event(5, "answer.completed", { message_id: "m1" }) });
    state = runReducer(state, { type: "event", event: event(6, "run.completed", { message_id: "m1" }) });
    expect(state.status).toBe("completed");
    expect(state.answerText).toBe("Thanos");
    expect(state.warnings).toEqual([]);
  });

  it("ignores a duplicate sequence and warns on invalid ordering", () => {
    let state = initialRunState(generation);
    state = runReducer(state, { type: "event", event: event(1, "run.started", { thread_id: "thread:test" }) });
    state = runReducer(state, { type: "event", event: event(2, "answer.started", { message_id: "m1" }) });
    state = runReducer(state, { type: "event", event: event(2, "answer.delta", { message_id: "m1", text: "ignored" }) });
    expect(state.answerText).toBe("");
    expect(state.warnings.join(" ")).toMatch(/graph.command|graph.noop/);
    expect(state.warnings.join(" ")).toMatch(/중복|역순/);
  });
});
