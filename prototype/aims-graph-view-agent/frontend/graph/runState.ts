import type {
  AgentEventEnvelope,
  AnswerDeltaPayload,
  FocusSubgraphCommand,
  GraphNoopPayload,
} from "@/graph/types";
import { errorMessageFromPayload, eventPayload } from "@/lib/protocol";

export type RunStatus =
  | "idle"
  | "connecting"
  | "running"
  | "answering"
  | "completed"
  | "cancelled"
  | "error";

export interface RunState {
  status: RunStatus;
  runId: string | null;
  graphGeneration: string;
  lastSeq: number;
  sawGraphPhase: boolean;
  answerStarted: boolean;
  answerCompleted: boolean;
  answerText: string;
  latestGraphCommand: FocusSubgraphCommand | null;
  latestGraphCommandSeq: number;
  latestGraphNoop: GraphNoopPayload | null;
  latestGraphNoopSeq: number;
  error: string | null;
  transportNote: string | null;
  warnings: string[];
  eventTypes: string[];
}

export type RunAction =
  | { type: "submit"; graphGeneration: string }
  | { type: "event"; event: AgentEventEnvelope }
  | { type: "transport.fallback"; reason: string }
  | { type: "transport.error"; message: string }
  | { type: "cancel" }
  | { type: "reset"; graphGeneration: string };

export function initialRunState(graphGeneration: string): RunState {
  return {
    status: "idle",
    runId: null,
    graphGeneration,
    lastSeq: 0,
    sawGraphPhase: false,
    answerStarted: false,
    answerCompleted: false,
    answerText: "",
    latestGraphCommand: null,
    latestGraphCommandSeq: 0,
    latestGraphNoop: null,
    latestGraphNoopSeq: 0,
    error: null,
    transportNote: null,
    warnings: [],
    eventTypes: [],
  };
}

function withWarning(state: RunState, warning: string): RunState {
  return { ...state, warnings: [...state.warnings, warning].slice(-8) };
}

function reduceEvent(state: RunState, event: AgentEventEnvelope): RunState {
  if (event.graph_generation !== state.graphGeneration) {
    return withWarning(
      state,
      `graph_generation 불일치로 ${event.type} 이벤트를 무시했습니다.`,
    );
  }
  if (state.runId && event.run_id !== state.runId) {
    return withWarning(state, `다른 run_id의 ${event.type} 이벤트를 무시했습니다.`);
  }
  if (event.seq <= state.lastSeq) {
    return withWarning(state, `중복 또는 역순 seq ${event.seq} 이벤트를 무시했습니다.`);
  }

  let next: RunState = {
    ...state,
    runId: state.runId ?? event.run_id,
    lastSeq: event.seq,
    eventTypes: [...state.eventTypes, event.type].slice(-20),
  };

  switch (event.type) {
    case "run.started":
      next.status = "running";
      break;
    case "graph.command":
      if (state.answerStarted) {
        next = withWarning(next, "graph.command가 answer.started 이후 도착했습니다.");
      }
      next.sawGraphPhase = true;
      next.latestGraphCommand = eventPayload<FocusSubgraphCommand>(event);
      next.latestGraphCommandSeq = event.seq;
      break;
    case "graph.noop":
      if (state.answerStarted) {
        next = withWarning(next, "graph.noop가 answer.started 이후 도착했습니다.");
      }
      next.sawGraphPhase = true;
      next.latestGraphNoop = eventPayload<GraphNoopPayload>(event);
      next.latestGraphNoopSeq = event.seq;
      break;
    case "answer.started":
      if (!state.sawGraphPhase) {
        next = withWarning(next, "answer.started 전에 graph.command 또는 graph.noop가 없습니다.");
      }
      next.answerStarted = true;
      next.status = "answering";
      break;
    case "answer.delta":
      if (!state.answerStarted) {
        next = withWarning(next, "answer.delta가 answer.started 전에 도착했습니다.");
      }
      next.answerText += eventPayload<AnswerDeltaPayload>(event).text;
      next.status = "answering";
      break;
    case "answer.completed":
      if (!state.answerStarted) {
        next = withWarning(next, "answer.completed가 answer.started 전에 도착했습니다.");
      }
      next.answerCompleted = true;
      next.status = "running";
      break;
    case "run.completed":
      if (!state.answerCompleted) {
        next = withWarning(next, "run.completed가 answer.completed 전에 도착했습니다.");
      }
      next.status = "completed";
      break;
    case "run.error":
      next.status = "error";
      next.error = errorMessageFromPayload(event.payload);
      break;
  }

  return next;
}

export function runReducer(state: RunState, action: RunAction): RunState {
  switch (action.type) {
    case "submit":
      return { ...initialRunState(action.graphGeneration), status: "connecting" };
    case "event":
      return reduceEvent(state, action.event);
    case "transport.fallback":
      return {
        ...state,
        transportNote: `백엔드에 연결하지 못해 동일 프로토콜의 로컬 mock으로 전환했습니다: ${action.reason}`,
      };
    case "transport.error":
      return { ...state, status: "error", error: action.message };
    case "cancel":
      return { ...state, status: "cancelled", error: null };
    case "reset":
      return initialRunState(action.graphGeneration);
  }
}
