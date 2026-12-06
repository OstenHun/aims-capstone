import type { AgentEventEnvelope, AgentRunRequest } from "@/graph/types";
import { parseAgentEvent } from "@/lib/protocol";
import { SseParser } from "@/lib/sse";

export type AgentTransportMode = "auto" | "live" | "mock";

export interface RunAgentOptions {
  request: AgentRunRequest;
  mode: AgentTransportMode;
  signal: AbortSignal;
  onEvent: (event: AgentEventEnvelope) => void;
  onFallback?: (reason: string) => void;
  endpoint?: string;
}

class AgentConnectionError extends Error {
  constructor(message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = "AgentConnectionError";
  }
}

const FALLBACK_HTTP_STATUSES = new Set([404, 502, 503, 504]);

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

export async function postAgentRun({
  request,
  signal,
  onEvent,
  endpoint = "/v1/agent/runs",
}: Omit<RunAgentOptions, "mode" | "onFallback">): Promise<void> {
  let response: Response;
  try {
    response = await fetch(endpoint, {
      method: "POST",
      headers: {
        Accept: "text/event-stream",
        "Content-Type": "application/json",
      },
      body: JSON.stringify(request),
      signal,
    });
  } catch (error) {
    if (signal.aborted || isAbortError(error)) {
      throw error;
    }
    throw new AgentConnectionError("Agent endpoint connection failed", {
      cause: error,
    });
  }

  if (!response.ok) {
    const message = `Agent endpoint returned ${response.status} ${response.statusText}`;
    if (FALLBACK_HTTP_STATUSES.has(response.status)) {
      throw new AgentConnectionError(message);
    }
    throw new Error(message);
  }
  if (!response.body) {
    throw new Error("Agent endpoint returned an empty response body");
  }
  const contentType = response.headers.get("content-type")?.toLowerCase();
  if (!contentType?.startsWith("text/event-stream")) {
    throw new Error(
      `Agent endpoint returned unsupported content type ${contentType ?? "unknown"}`,
    );
  }

  const decoder = new TextDecoder();
  let eventCount = 0;
  let terminalEventSeen = false;
  const parser = new SseParser((message) => {
    let raw: unknown;
    try {
      raw = JSON.parse(message.data);
    } catch {
      throw new Error(`Invalid JSON in SSE event ${message.event}`);
    }
    const event = parseAgentEvent(raw);
    if (message.event !== "message" && message.event !== event.type) {
      throw new Error(
        `SSE event name ${message.event} does not match envelope type ${event.type}`,
      );
    }
    eventCount += 1;
    terminalEventSeen = event.type === "run.completed" || event.type === "run.error";
    onEvent(event);
  });

  const reader = response.body.getReader();
  let streamCompleted = false;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        break;
      }
      parser.feed(decoder.decode(value, { stream: true }));
    }
    parser.feed(decoder.decode());
    parser.finish();
    if (eventCount === 0) {
      throw new Error("Agent SSE stream ended without any events");
    }
    if (!terminalEventSeen) {
      throw new Error("Agent SSE stream ended before a terminal event");
    }
    streamCompleted = true;
  } finally {
    if (!streamCompleted) {
      try {
        await reader.cancel();
      } catch {
        // Preserve the original stream/parser error.
      }
    }
    reader.releaseLock();
  }
}

function abortError() {
  return new DOMException("The operation was aborted", "AbortError");
}

function wait(ms: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) {
    return Promise.reject(abortError());
  }
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      globalThis.clearTimeout(timer);
      reject(abortError());
    };
    const timer = globalThis.setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

function mockEvents(request: AgentRunRequest): AgentEventEnvelope[] {
  const runId = "00000000-0000-4000-8000-000000000001";
  const commandId = "00000000-0000-4000-8000-000000000002";
  const messageId = "mock-message-1";
  const isMissingTargetDemo = /누락|missing/i.test(request.question);
  const isUnsupportedDemo = /지원하지|unsupported/i.test(request.question);
  const nodeIds = [
        "project-ams",
        "decision-metrics-retention",
        "technology-thanos",
        "rationale-long-term-retention",
        "document-ams-final-report",
      ];
  const edgeIds = ["ams-decision", "decision-thanos", "thanos-rationale", "rationale-document"];
  const relationTypes = [
    "HAS_DECISION",
    "SELECTED_TECHNOLOGY",
    "EXPLAINED_BY",
    "DOCUMENTED_IN",
  ];
  const answer = isMissingTargetDemo
    ? "요청한 대상이 현재 그래프에 없어 전체 개요로 돌아갔습니다."
    : isUnsupportedDemo
      ? "현재 Phase 1 그래프가 지원하지 않는 질문이라 전체 개요를 유지했습니다."
      : "AMS는 Prometheus 단독 보존의 한계를 보완하고 학기 이후의 메트릭 추이를 분석하기 위해 Thanos를 장기 저장 기술로 선택했습니다. 이 결정과 근거는 AMS 최종보고서에 기록되어 있습니다.";
  const chunks = answer.match(/.{1,24}/gu) ?? [answer];
  let seq = 1;
  const timestamp = (offset: number) =>
    new Date(Date.UTC(2026, 7, 19, 5, 0, offset)).toISOString();
  const make = (type: AgentEventEnvelope["type"], payload: unknown) => ({
    protocol_version: "aims.agent.v1" as const,
    run_id: runId,
    seq: seq++,
    type,
    graph_generation: request.graph_generation,
    timestamp: timestamp(seq),
    payload,
  });

  return [
    make("run.started", { thread_id: request.thread_id }),
    isMissingTargetDemo || isUnsupportedDemo
      ? make("graph.noop", {
          reason: isMissingTargetDemo ? "invalid_graph_context" : "unsupported_question",
          fallback: "show_overview",
        })
      : make("graph.command", {
          command_id: commandId,
          op: "focus_subgraph",
          targets: { node_ids: nodeIds, edge_ids: edgeIds },
          relation_types: relationTypes,
          view: { fit: "targets", padding_px: 48 },
          emphasis: { dim_others: true, hide_unrelated_edges: true },
          transition: { duration_ms: 600 },
          fallback: "show_overview",
        }),
    make("answer.started", { message_id: messageId }),
    ...chunks.map((text) =>
      make("answer.delta", { message_id: messageId, text }),
    ),
    make("answer.completed", { message_id: messageId }),
    make("run.completed", { message_id: messageId }),
  ].map((event) => parseAgentEvent(event));
}

export async function streamMockAgentRun(
  request: AgentRunRequest,
  signal: AbortSignal,
  onEvent: (event: AgentEventEnvelope) => void,
) {
  for (const event of mockEvents(request)) {
    await wait(event.type === "answer.delta" ? 85 : 140, signal);
    onEvent(event);
  }
}

export async function runAgent(options: RunAgentOptions): Promise<"live" | "mock"> {
  if (options.mode === "mock") {
    await streamMockAgentRun(options.request, options.signal, options.onEvent);
    return "mock";
  }

  try {
    await postAgentRun(options);
    return "live";
  } catch (error) {
    if (options.signal.aborted || isAbortError(error)) {
      throw error;
    }
    if (options.mode === "live" || !(error instanceof AgentConnectionError)) {
      throw error;
    }
    const reason = error instanceof Error ? error.message : "Unknown transport error";
    options.onFallback?.(reason);
    await streamMockAgentRun(options.request, options.signal, options.onEvent);
    return "mock";
  }
}
