import {
  AIMS_PROTOCOL_VERSION,
  type AgentEventEnvelope,
  type AgentEventType,
  type AnswerCompletedPayload,
  type AnswerDeltaPayload,
  type FocusSubgraphCommand,
  type GraphNoopPayload,
  type MessagePayload,
  type RunErrorPayload,
  type RunStartedPayload,
} from "@/graph/types";

const EVENT_TYPES: ReadonlySet<AgentEventType> = new Set([
  "run.started",
  "graph.command",
  "graph.noop",
  "answer.started",
  "answer.delta",
  "answer.completed",
  "run.completed",
  "run.error",
]);

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const IDENTIFIER_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._:/-]*$/;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function assertRecord(value: unknown, path: string): Record<string, unknown> {
  if (!isRecord(value)) {
    throw new Error(`${path} must be an object`);
  }
  return value;
}

function assertExactKeys(
  record: Record<string, unknown>,
  allowed: readonly string[],
  path: string,
) {
  const allowedSet = new Set(allowed);
  const extras = Object.keys(record).filter((key) => !allowedSet.has(key));
  if (extras.length > 0) {
    throw new Error(`${path} has unsupported fields: ${extras.join(", ")}`);
  }
}

function assertString(value: unknown, path: string): string {
  if (typeof value !== "string" || value.length === 0) {
    throw new Error(`${path} must be a non-empty string`);
  }
  return value;
}

function assertBoundedString(
  value: unknown,
  path: string,
  min: number,
  max: number,
): string {
  const text = assertString(value, path);
  const codePointLength = Array.from(text).length;
  if (codePointLength < min || codePointLength > max) {
    throw new Error(`${path} must contain between ${min} and ${max} characters`);
  }
  return text;
}

function assertIdentifier(value: unknown, path: string): string {
  const identifier = assertBoundedString(value, path, 1, 128);
  if (!IDENTIFIER_PATTERN.test(identifier)) {
    throw new Error(`${path} must be a canonical identifier`);
  }
  return identifier;
}

function assertBoolean(value: unknown, path: string): boolean {
  if (typeof value !== "boolean") {
    throw new Error(`${path} must be a boolean`);
  }
  return value;
}

function assertBoundedInteger(
  value: unknown,
  path: string,
  min: number,
  max: number,
): number {
  if (!Number.isInteger(value) || (value as number) < min || (value as number) > max) {
    throw new Error(`${path} must be an integer between ${min} and ${max}`);
  }
  return value as number;
}

function assertUniqueIdentifiers(
  value: unknown,
  path: string,
  min: number,
  max: number,
): string[] {
  if (!Array.isArray(value) || value.length < min || value.length > max) {
    throw new Error(`${path} must contain between ${min} and ${max} strings`);
  }
  const strings = value.map((item, index) =>
    assertIdentifier(item, `${path}[${index}]`),
  );
  if (new Set(strings).size !== strings.length) {
    throw new Error(`${path} must not contain duplicates`);
  }
  return strings;
}

export function parseFocusSubgraphCommand(value: unknown): FocusSubgraphCommand {
  const payload = assertRecord(value, "graph.command.payload");
  assertExactKeys(
    payload,
    [
      "command_id",
      "op",
      "targets",
      "relation_types",
      "view",
      "emphasis",
      "transition",
      "fallback",
    ],
    "graph.command.payload",
  );

  const commandId = assertString(payload.command_id, "payload.command_id");
  if (!UUID_PATTERN.test(commandId)) {
    throw new Error("payload.command_id must be a UUID");
  }
  if (payload.op !== "focus_subgraph") {
    throw new Error("payload.op must be focus_subgraph");
  }

  const targets = assertRecord(payload.targets, "payload.targets");
  assertExactKeys(targets, ["node_ids", "edge_ids"], "payload.targets");
  const nodeIds = assertUniqueIdentifiers(
    targets.node_ids,
    "payload.targets.node_ids",
    1,
    50,
  );
  const edgeIds = assertUniqueIdentifiers(
    targets.edge_ids,
    "payload.targets.edge_ids",
    0,
    100,
  );

  const relationTypes = assertUniqueIdentifiers(
    payload.relation_types,
    "payload.relation_types",
    0,
    20,
  );

  const view = assertRecord(payload.view, "payload.view");
  assertExactKeys(view, ["fit", "padding_px"], "payload.view");
  if (view.fit !== "targets") {
    throw new Error("payload.view.fit must be targets");
  }
  const padding = assertBoundedInteger(view.padding_px, "payload.view.padding_px", 0, 256);

  const emphasis = assertRecord(payload.emphasis, "payload.emphasis");
  assertExactKeys(
    emphasis,
    ["dim_others", "hide_unrelated_edges"],
    "payload.emphasis",
  );

  const transition = assertRecord(payload.transition, "payload.transition");
  assertExactKeys(transition, ["duration_ms"], "payload.transition");
  const duration = assertBoundedInteger(
    transition.duration_ms,
    "payload.transition.duration_ms",
    0,
    5_000,
  );

  if (payload.fallback !== "show_overview") {
    throw new Error("payload.fallback must be show_overview");
  }

  return {
    command_id: commandId,
    op: "focus_subgraph",
    targets: { node_ids: nodeIds, edge_ids: edgeIds },
    relation_types: relationTypes,
    view: { fit: "targets", padding_px: padding },
    emphasis: {
      dim_others: assertBoolean(emphasis.dim_others, "payload.emphasis.dim_others"),
      hide_unrelated_edges: assertBoolean(
        emphasis.hide_unrelated_edges,
        "payload.emphasis.hide_unrelated_edges",
      ),
    },
    transition: { duration_ms: duration },
    fallback: "show_overview",
  };
}

export function parseGraphNoopPayload(value: unknown): GraphNoopPayload {
  const payload = assertRecord(value, "graph.noop.payload");
  assertExactKeys(payload, ["reason", "fallback"], "graph.noop.payload");
  const reasons: GraphNoopPayload["reason"][] = [
    "unsupported_question",
    "invalid_graph_context",
    "invalid_planner_command",
    "cancelled",
  ];
  if (!reasons.includes(payload.reason as GraphNoopPayload["reason"])) {
    throw new Error("graph.noop.payload.reason is invalid");
  }
  if (payload.fallback !== "show_overview") {
    throw new Error("graph.noop.payload.fallback must be show_overview");
  }
  return {
    reason: payload.reason as GraphNoopPayload["reason"],
    fallback: "show_overview",
  };
}

export function parseAnswerDeltaPayload(value: unknown): AnswerDeltaPayload {
  const payload = assertRecord(value, "answer.delta.payload");
  assertExactKeys(payload, ["message_id", "text"], "answer.delta.payload");
  return {
    message_id: assertIdentifier(payload.message_id, "payload.message_id"),
    text: assertBoundedString(payload.text, "payload.text", 1, 1_000),
  };
}

function parseRunStartedPayload(value: unknown): RunStartedPayload {
  const payload = assertRecord(value, "run.started.payload");
  assertExactKeys(payload, ["thread_id"], "run.started.payload");
  return {
    thread_id: assertIdentifier(payload.thread_id, "payload.thread_id"),
  };
}

function parseMessagePayload(value: unknown, path: string): MessagePayload {
  const payload = assertRecord(value, path);
  assertExactKeys(payload, ["message_id"], path);
  return {
    message_id: assertIdentifier(payload.message_id, "payload.message_id"),
  };
}

function parseAnswerCompletedPayload(value: unknown): AnswerCompletedPayload {
  const payload = assertRecord(value, "answer.completed.payload");
  assertExactKeys(payload, ["message_id", "citations"], "answer.completed.payload");
  const messageId = assertIdentifier(payload.message_id, "payload.message_id");
  if (payload.citations === undefined) {
    return { message_id: messageId };
  }
  if (!Array.isArray(payload.citations) || payload.citations.length > 20) {
    throw new Error("payload.citations must contain at most 20 citations");
  }
  const citations = payload.citations.map((value, index) => {
    const citation = assertRecord(value, `payload.citations[${index}]`);
    assertExactKeys(
      citation,
      ["source_id", "title"],
      `payload.citations[${index}]`,
    );
    return {
      source_id: assertIdentifier(
        citation.source_id,
        `payload.citations[${index}].source_id`,
      ),
      title: assertBoundedString(
        citation.title,
        `payload.citations[${index}].title`,
        1,
        200,
      ),
    };
  });
  return { message_id: messageId, citations };
}

function parseRunErrorPayload(value: unknown): RunErrorPayload {
  const payload = assertRecord(value, "run.error.payload");
  assertExactKeys(payload, ["code", "message", "retryable"], "run.error.payload");
  if (payload.code !== "internal_error" && payload.code !== "run_cancelled") {
    throw new Error("payload.code is not a supported run error code");
  }
  return {
    code: payload.code,
    message: assertBoundedString(payload.message, "payload.message", 1, 256),
    retryable: assertBoolean(payload.retryable, "payload.retryable"),
  };
}

export function parseAgentEvent(value: unknown): AgentEventEnvelope {
  const envelope = assertRecord(value, "event");
  assertExactKeys(
    envelope,
    [
      "protocol_version",
      "run_id",
      "seq",
      "type",
      "graph_generation",
      "timestamp",
      "payload",
    ],
    "event",
  );

  if (envelope.protocol_version !== AIMS_PROTOCOL_VERSION) {
    throw new Error(`Unsupported protocol_version: ${String(envelope.protocol_version)}`);
  }
  const runId = assertString(envelope.run_id, "event.run_id");
  if (!UUID_PATTERN.test(runId)) {
    throw new Error("event.run_id must be a UUID");
  }
  const seq = assertBoundedInteger(envelope.seq, "event.seq", 1, Number.MAX_SAFE_INTEGER);
  if (!EVENT_TYPES.has(envelope.type as AgentEventType)) {
    throw new Error(`Unsupported event.type: ${String(envelope.type)}`);
  }
  const type = envelope.type as AgentEventType;
  const graphGeneration = assertIdentifier(
    envelope.graph_generation,
    "event.graph_generation",
  );
  const timestamp = assertString(envelope.timestamp, "event.timestamp");
  if (Number.isNaN(Date.parse(timestamp))) {
    throw new Error("event.timestamp must be ISO-8601 compatible");
  }

  let payload = envelope.payload;
  switch (type) {
    case "run.started":
      payload = parseRunStartedPayload(payload);
      break;
    case "graph.command":
      payload = parseFocusSubgraphCommand(payload);
      break;
    case "graph.noop":
      payload = parseGraphNoopPayload(payload);
      break;
    case "answer.started":
      payload = parseMessagePayload(payload, "answer.started.payload");
      break;
    case "answer.delta":
      payload = parseAnswerDeltaPayload(payload);
      break;
    case "answer.completed":
      payload = parseAnswerCompletedPayload(payload);
      break;
    case "run.completed":
      payload = parseMessagePayload(payload, "run.completed.payload");
      break;
    case "run.error":
      payload = parseRunErrorPayload(payload);
      break;
  }

  return {
    protocol_version: AIMS_PROTOCOL_VERSION,
    run_id: runId,
    seq,
    type,
    graph_generation: graphGeneration,
    timestamp,
    payload,
  };
}

export function eventPayload<T>(event: AgentEventEnvelope): T {
  return event.payload as T;
}

export function errorMessageFromPayload(payload: unknown): string {
  if (isRecord(payload) && typeof payload.message === "string") {
    return payload.message;
  }
  return "에이전트 실행 중 오류가 발생했습니다.";
}
