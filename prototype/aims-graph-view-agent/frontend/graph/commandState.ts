import type { GraphCommandResult, GraphCommandStatus } from "@/graph/types";

export interface GraphEventExecutionCursor {
  command: number;
  noop: number;
}

export function createGraphEventExecutionCursor(): GraphEventExecutionCursor {
  return { command: 0, noop: 0 };
}

export function claimGraphEventExecution(
  cursor: GraphEventExecutionCursor,
  kind: keyof GraphEventExecutionCursor,
  seq: number,
): boolean {
  if (seq <= cursor[kind]) {
    return false;
  }
  cursor[kind] = seq;
  return true;
}

export interface CommandHistoryItem {
  commandId: string;
  seq: number;
  status: Exclude<GraphCommandStatus, "idle">;
  message?: string;
}

export interface CommandState {
  activeCommandId: string | null;
  activeSeq: number;
  status: GraphCommandStatus;
  history: CommandHistoryItem[];
}

export type CommandAction =
  | { type: "begin"; commandId: string; seq: number }
  | { type: "finish"; result: GraphCommandResult }
  | { type: "fail"; commandId: string; message: string }
  | { type: "supersede"; message?: string }
  | { type: "cancel"; message?: string }
  | { type: "reset" };

export const INITIAL_COMMAND_STATE: CommandState = {
  activeCommandId: null,
  activeSeq: 0,
  status: "idle",
  history: [],
};

function appendHistory(state: CommandState, item: CommandHistoryItem) {
  return [...state.history, item].slice(-8);
}

export function commandReducer(
  state: CommandState,
  action: CommandAction,
): CommandState {
  switch (action.type) {
    case "begin": {
      let history = state.history;
      if (state.activeCommandId && state.status === "running") {
        history = appendHistory(state, {
          commandId: state.activeCommandId,
          seq: state.activeSeq,
          status: "superseded",
          message: "새 명령이 기존 명령을 대체했습니다.",
        });
      }
      return {
        activeCommandId: action.commandId,
        activeSeq: action.seq,
        status: "running",
        history,
      };
    }
    case "finish":
      if (
        action.result.commandId !== state.activeCommandId ||
        state.status !== "running"
      ) {
        return state;
      }
      return {
        ...state,
        status: action.result.status,
        history: appendHistory(state, {
          commandId: action.result.commandId,
          seq: state.activeSeq,
          status: action.result.status,
          message: action.result.message,
        }),
      };
    case "fail":
      if (action.commandId !== state.activeCommandId || state.status !== "running") {
        return state;
      }
      return {
        ...state,
        status: "failed",
        history: appendHistory(state, {
          commandId: action.commandId,
          seq: state.activeSeq,
          status: "failed",
          message: action.message,
        }),
      };
    case "supersede":
      if (!state.activeCommandId || state.status !== "running") {
        return state;
      }
      return {
        ...state,
        activeCommandId: null,
        status: "superseded",
        history: appendHistory(state, {
          commandId: state.activeCommandId,
          seq: state.activeSeq,
          status: "superseded",
          message: action.message ?? "새 실행이 기존 명령을 대체했습니다.",
        }),
      };
    case "cancel":
      if (!state.activeCommandId || state.status !== "running") {
        return state;
      }
      return {
        ...state,
        status: "cancelled",
        history: appendHistory(state, {
          commandId: state.activeCommandId,
          seq: state.activeSeq,
          status: "cancelled",
          message: action.message,
        }),
      };
    case "reset":
      return INITIAL_COMMAND_STATE;
  }
}
