import { type Answer, type Payloads, type Refs, type WireEvent, requireValid } from "./protocol";

export type RunState = {
  seq: number;
  phase: "connecting" | "running" | "graph" | "answering" | "answer-done" | "invalidated" | "terminal";
  notice?: Payloads["retrieval.notice"];
  graph?: Payloads["graph.noop"];
  answer?: Answer;
  parts: string[];
  terminal?: Extract<WireEvent, { type: "run.completed" | "run.error" | "run.cancelled" }>;
};
export const initialRun = (): RunState => ({ seq: 0, phase: "connecting", parts: [] });

function sameRefs(answer: Answer | undefined, refs: Refs) {
  requireValid(answer && answer.answer_id === refs.answer_id && answer.bundle_id === refs.bundle_id && answer.generation === refs.generation);
}

/** Ordered synthetic run. No UI, fetch, or cancellation side effects. */
export function advance(state: RunState, event: WireEvent): RunState {
  requireValid(state.phase !== "terminal" && event.seq === state.seq + 1);
  requireValid(event.type === "run.started" || state.seq > 0 || event.type === "run.error" || event.type === "run.cancelled");
  const next = { ...state, seq: event.seq };
  switch (event.type) {
    case "run.started":
      requireValid(state.phase === "connecting");
      return { ...next, phase: "running" };
    case "retrieval.notice":
      requireValid(state.phase === "running" && !state.notice);
      return { ...next, notice: event.payload };
    case "graph.noop":
      requireValid(state.phase === "running" && (!state.notice || event.payload.reason_code === "no_evidence"));
      requireValid(event.payload.reason_code === "no_graph_context"
        ? event.payload.bundle_id && event.payload.generation
        : event.payload.bundle_id === null && event.payload.generation === null);
      return { ...next, phase: "graph", graph: event.payload };
    case "answer.started": {
      const p = event.payload;
      requireValid(state.phase === "graph" && state.graph?.reason_code === "no_graph_context");
      requireValid(p.bundle_id === state.graph.bundle_id && p.generation === state.graph.generation);
      const ids = new Set(p.citations.map(c => c.evidence_id));
      requireValid(ids.size === p.citations.length);
      requireValid(p.claims.every((c, i) => c.part_index === i && c.evidence_ids.every(id => ids.has(id))));
      const used = new Set(p.claims.flatMap(c => c.evidence_ids));
      requireValid(used.size === ids.size);
      return { ...next, phase: "answering", answer: p };
    }
    case "answer.delta":
      requireValid(state.phase === "answering");
      sameRefs(state.answer, event.payload);
      // In v0 each delta is one complete cited part, not a token fragment.
      requireValid(event.payload.part_index === state.parts.length && state.parts.length < state.answer!.claims.length);
      return { ...next, parts: [...state.parts, event.payload.text] };
    case "answer.completed":
      requireValid(state.phase === "answering");
      sameRefs(state.answer, event.payload);
      requireValid(event.payload.part_count === state.parts.length && state.parts.length === state.answer!.claims.length);
      return { ...next, phase: "answer-done" };
    case "result.invalidated":
      requireValid(["graph", "answering", "answer-done"].includes(state.phase) && state.graph?.reason_code === "no_graph_context");
      return { ...next, phase: "invalidated", answer: undefined, parts: [] };
    case "run.completed":
      if (event.payload.outcome === "answered") requireValid(state.phase === "answer-done" && event.payload.reason_code === null);
      else requireValid(state.phase === "graph" && state.graph?.reason_code !== "no_graph_context" && event.payload.reason_code === state.graph?.reason_code);
      return { ...next, phase: "terminal", terminal: event };
    case "run.error":
    case "run.cancelled":
      requireValid(!state.graph || state.graph.reason_code !== "no_graph_context" || state.phase === "invalidated");
      return { ...next, phase: "terminal", terminal: event, answer: undefined, parts: [] };
  }
}
