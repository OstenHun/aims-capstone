import { describe, expect, it } from "vitest";

import {
  claimGraphEventExecution,
  commandReducer,
  createGraphEventExecutionCursor,
  INITIAL_COMMAND_STATE,
} from "@/graph/commandState";

describe("graph event execution cursor", () => {
  it("accepts the same noop sequence again after a new-run reset", () => {
    let cursor = createGraphEventExecutionCursor();
    expect(claimGraphEventExecution(cursor, "noop", 2)).toBe(true);
    expect(claimGraphEventExecution(cursor, "noop", 2)).toBe(false);

    cursor = createGraphEventExecutionCursor();
    expect(claimGraphEventExecution(cursor, "noop", 2)).toBe(true);
  });
});

describe("commandReducer", () => {
  it("marks an active transition as superseded when a new command begins", () => {
    let state = commandReducer(INITIAL_COMMAND_STATE, { type: "begin", commandId: "one", seq: 2 });
    state = commandReducer(state, { type: "begin", commandId: "two", seq: 8 });
    expect(state.activeCommandId).toBe("two");
    expect(state.status).toBe("running");
    expect(state.history).toContainEqual(expect.objectContaining({ commandId: "one", status: "superseded" }));
  });

  it("ignores a stale completion", () => {
    const state = commandReducer(INITIAL_COMMAND_STATE, { type: "begin", commandId: "current", seq: 3 });
    const next = commandReducer(state, {
      type: "finish",
      result: { commandId: "stale", status: "completed", missingNodeIds: [], missingEdgeIds: [] },
    });
    expect(next).toBe(state);
  });

  it("records explicit new-run supersession", () => {
    let state = commandReducer(INITIAL_COMMAND_STATE, { type: "begin", commandId: "old", seq: 7 });
    state = commandReducer(state, { type: "supersede", message: "new question" });
    expect(state.status).toBe("superseded");
    expect(state.activeCommandId).toBeNull();
    expect(state.history.at(-1)).toMatchObject({ commandId: "old", status: "superseded" });
  });

  it("keeps an explicit cancellation when an adapter settles late", () => {
    let state = commandReducer(INITIAL_COMMAND_STATE, {
      type: "begin",
      commandId: "active",
      seq: 4,
    });
    state = commandReducer(state, { type: "cancel", message: "cancelled" });
    const cancelled = state;

    state = commandReducer(state, {
      type: "finish",
      result: {
        commandId: "active",
        status: "superseded",
        missingNodeIds: [],
        missingEdgeIds: [],
      },
    });
    expect(state).toBe(cancelled);
    expect(state.status).toBe("cancelled");

    state = commandReducer(state, {
      type: "fail",
      commandId: "active",
      message: "late failure",
    });
    expect(state).toBe(cancelled);
    expect(state.history).toHaveLength(1);
  });
});
