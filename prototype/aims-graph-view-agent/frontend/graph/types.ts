export const AIMS_PROTOCOL_VERSION = "aims.agent.v1" as const;

export type AimsProtocolVersion = typeof AIMS_PROTOCOL_VERSION;

export type NodeKind =
  | "project"
  | "decision"
  | "rationale"
  | "document"
  | "technology"
  | "topic";

export interface GraphNodeData {
  id: string;
  label: string;
  kind: NodeKind;
  summary: string;
  x?: number;
  y?: number;
}

export interface GraphEdgeData {
  id: string;
  source: string;
  target: string;
  type: string;
  label: string;
}

export interface GraphFixture {
  nodes: GraphNodeData[];
  edges: GraphEdgeData[];
}

export type RendererKind = "cytoscape" | "g6";

export interface GraphViewport {
  zoom: number;
  x: number;
  y: number;
}

export interface GraphSelection {
  kind: "node" | "edge";
  id: string;
}

export interface AgentRunRequest {
  protocol_version: AimsProtocolVersion;
  thread_id: string;
  question: string;
  graph_generation: string;
}

export type AgentEventType =
  | "run.started"
  | "graph.command"
  | "graph.noop"
  | "answer.started"
  | "answer.delta"
  | "answer.completed"
  | "run.completed"
  | "run.error";

export interface AgentEventEnvelope<T = unknown> {
  protocol_version: AimsProtocolVersion;
  run_id: string;
  seq: number;
  type: AgentEventType;
  graph_generation: string;
  timestamp: string;
  payload: T;
}

export interface GraphCommandTargets {
  node_ids: string[];
  edge_ids: string[];
}

export interface GraphCommandView {
  fit: "targets";
  padding_px: number;
}

export interface GraphCommandEmphasis {
  dim_others: boolean;
  hide_unrelated_edges: boolean;
}

export interface GraphCommandTransition {
  duration_ms: number;
}

export type GraphCommandFallback = "show_overview";

export interface FocusSubgraphCommand {
  op: "focus_subgraph";
  command_id: string;
  targets: GraphCommandTargets;
  relation_types: string[];
  view: GraphCommandView;
  emphasis: GraphCommandEmphasis;
  transition: GraphCommandTransition;
  fallback: GraphCommandFallback;
}

export interface ResetGraphCommand {
  op: "reset_view";
  command_id: string;
  transition?: GraphCommandTransition;
}

export interface CancelGraphCommand {
  op: "cancel_transition";
  command_id: string;
}

export type GraphCommandPayload =
  FocusSubgraphCommand;

export type LocalGraphCommand =
  | ResetGraphCommand
  | CancelGraphCommand;

export interface GraphNoopPayload {
  reason:
    | "unsupported_question"
    | "invalid_graph_context"
    | "invalid_planner_command"
    | "cancelled";
  fallback: "show_overview";
}

export interface AnswerDeltaPayload {
  message_id: string;
  text: string;
}

export interface RunStartedPayload {
  thread_id: string;
}

export interface MessagePayload {
  message_id: string;
}

export interface Citation {
  source_id: string;
  title: string;
}

export interface AnswerCompletedPayload extends MessagePayload {
  citations?: Citation[];
}

export interface RunErrorPayload {
  code: "internal_error" | "run_cancelled";
  message: string;
  retryable: boolean;
}

export type GraphCommandStatus =
  | "idle"
  | "running"
  | "completed"
  | "superseded"
  | "cancelled"
  | "failed";

export interface GraphCommandResult {
  commandId: string;
  status: Exclude<GraphCommandStatus, "idle" | "running">;
  missingNodeIds: string[];
  missingEdgeIds: string[];
  message?: string;
}

export interface GraphTransitionOptions {
  commandId: string;
  durationMs: number;
  easing: "linear" | "ease" | "ease-in" | "ease-out" | "ease-in-out";
  reducedMotion: boolean;
}

export interface GraphAdapter {
  readonly renderer: RendererKind;
  focus(
    nodeIds: string[],
    options: GraphTransitionOptions,
    zoom?: number,
    padding?: number,
  ): Promise<GraphCommandResult>;
  fit(options: GraphTransitionOptions): Promise<GraphCommandResult>;
  highlight(
    nodeIds: string[],
    edgeIds: string[],
    options: GraphTransitionOptions,
  ): Promise<GraphCommandResult>;
  dimUnrelated(
    nodeIds: string[],
    edgeIds: string[],
    enabled: boolean,
    hideUnrelatedEdges: boolean,
    options: GraphTransitionOptions,
  ): Promise<GraphCommandResult>;
  filterRelations(
    relationTypes: string[],
    options: GraphTransitionOptions,
  ): Promise<GraphCommandResult>;
  reset(options: GraphTransitionOptions): Promise<GraphCommandResult>;
  cancel(reason?: string): void;
  getViewport?(): GraphViewport | null;
  setViewport?(view: GraphViewport): Promise<void>;
  panBy?(x: number, y: number): Promise<void>;
  zoomBy?(factor: number): Promise<void>;
}
