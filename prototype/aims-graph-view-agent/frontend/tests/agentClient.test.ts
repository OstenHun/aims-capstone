import { afterEach, describe, expect, it, vi } from "vitest";

import { runAgent } from "@/lib/agentClient";
import type { AgentRunRequest } from "@/graph/types";

const request: AgentRunRequest = {
  protocol_version: "aims.agent.v1",
  thread_id: "thread:test",
  question: "AMS에서 Thanos를 왜 도입했어?",
  graph_generation: "aims-demo-2026-08-18",
};

function sse(type: string, seq: number, payload: unknown): string {
  const event = {
    protocol_version: "aims.agent.v1",
    run_id: "00000000-0000-4000-8000-000000000001",
    seq,
    type,
    graph_generation: request.graph_generation,
    timestamp: `2026-08-19T05:00:${String(seq).padStart(2, "0")}.000Z`,
    payload,
  };
  return `event: ${type}\nid: ${seq}\ndata: ${JSON.stringify(event)}\n\n`;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("runAgent auto fallback boundary", () => {
  it("uses the deterministic mock when the endpoint is unavailable", async () => {
    vi.useFakeTimers();
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("network down"));
    const events: string[] = [];
    const onFallback = vi.fn();

    const run = runAgent({
      request,
      mode: "auto",
      signal: new AbortController().signal,
      onEvent: (event) => events.push(event.type),
      onFallback,
    });
    await vi.runAllTimersAsync();

    await expect(run).resolves.toBe("mock");
    expect(onFallback).toHaveBeenCalledOnce();
    expect(events[0]).toBe("run.started");
    expect(events.at(-1)).toBe("run.completed");
  });

  it("surfaces an accepted stream that ends before a terminal event", async () => {
    const body = sse("run.started", 1, { thread_id: request.thread_id });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(body, {
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
    }));
    const onFallback = vi.fn();
    const onEvent = vi.fn();

    await expect(runAgent({
      request,
      mode: "auto",
      signal: new AbortController().signal,
      onEvent,
      onFallback,
    })).rejects.toThrow(/terminal event/);
    expect(onEvent).toHaveBeenCalledOnce();
    expect(onFallback).not.toHaveBeenCalled();
  });

  it("surfaces malformed protocol data after accepting an SSE response", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(
      "event: run.started\ndata: not-json\n\n",
      { status: 200, headers: { "Content-Type": "text/event-stream" } },
    ));
    const onFallback = vi.fn();

    await expect(runAgent({
      request,
      mode: "auto",
      signal: new AbortController().signal,
      onEvent: vi.fn(),
      onFallback,
    })).rejects.toThrow(/Invalid JSON/);
    expect(onFallback).not.toHaveBeenCalled();
  });

  it("does not hide an authorization response behind the demo mock", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, {
      status: 401,
      statusText: "Unauthorized",
    }));
    const onFallback = vi.fn();

    await expect(runAgent({
      request,
      mode: "auto",
      signal: new AbortController().signal,
      onEvent: vi.fn(),
      onFallback,
    })).rejects.toThrow(/401 Unauthorized/);
    expect(onFallback).not.toHaveBeenCalled();
  });
});
