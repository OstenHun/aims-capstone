import { describe, expect, it, vi } from "vitest";
import { startRun, type View } from "../lib/run";
import { HttpError, transport } from "../lib/transport";
import { abstained, control, encode, id, normal } from "./helpers";
import graphWire from "./graph-wire.json";
import { parseSnapshot, type GraphSnapshot } from "../graph/snapshot";

function harness(delayedHeaders = false, snapshot?: GraphSnapshot) {
  let stream!: ReadableStreamDefaultController<Uint8Array>;
  let headers!: (response: Response) => void;
  const body = new ReadableStream<Uint8Array>({ start(c) { stream = c; } });
  const response = new Response(body, { headers: { "X-AIMS-Run-ID": id, "Content-Type": "text/event-stream; charset=utf-8" } });
  const api = {
    start: vi.fn((_question: string, signal: AbortSignal) => {
      signal.addEventListener("abort", () => { try { stream.error(new Error("aborted")); } catch { /* already closed */ } });
      return delayedHeaders ? new Promise<Response>(resolve => { headers = resolve; }) : Promise.resolve(response);
    }),
    cancel: vi.fn(async (runId: string) => { expect(runId).toBe(id); }),
  };
  const views: View[] = [];
  const run = startRun(" question ", view => views.push(view), api, 1000, undefined, snapshot);
  return { run, api, views, latest: () => views.at(-1)!, headers: () => headers(response),
    send: (...events: unknown[]) => stream.enqueue(new TextEncoder().encode(events.map(encode).join(""))),
    close: () => stream.close(), fail: () => stream.error(new Error("network")) };
}

describe("publication and cancellation races", () => {
  it.each(["generation", "binding"])("discards both graph and answer before publishing a %s mismatch", fault => {
    const graph = parseSnapshot(structuredClone(graphWire.snapshot));
    if (fault === "generation") graph.generation = "old";
    else graph.bindings[0].citation.source_version = "old";
    const h = harness(false, graph); h.send(...graphWire.events); h.close();
    return h.run.done.then(() => {
      expect(h.latest()).toMatchObject({ status: "error", graphUnavailable: true, parts: [] });
      expect(h.views.every(view => !view.answer && !view.parts.length)).toBe(true);
      expect(h.api.cancel).toHaveBeenCalledWith(id);
    });
  });
  it.each([
    ["no_evidence", "접근 가능한 근거"],
    ["conflicting_evidence", "충돌"],
    ["partial_result_not_approved", "일부만"],
  ])("explains abstention without exposing hidden source counts: %s", async (reason, message) => {
    const events = structuredClone(abstained);
    events[1].payload.reason_code = reason; events[2].payload.reason_code = reason;
    const h = harness(); h.send(...events); h.close(); await h.run.done;
    expect(h.latest()).toMatchObject({ status: "abstained", parts: [] });
    expect(h.latest().message).toContain(message);
  });
  it("streams parts before completion and requires terminal + EOF", async () => {
    const h = harness(); h.send(...normal.slice(0, 4));
    await vi.waitFor(() => expect(h.latest().parts).toHaveLength(1));
    expect(h.latest().status).toBe("answering");
    h.send(normal[4]);
    await Promise.resolve(); expect(h.latest().status).not.toBe("completed");
    h.send(normal[5]);
    await vi.waitFor(() => expect(h.latest().status).toBe("finishing"));
    h.close(); await h.run.done;
    expect(h.latest().status).toBe("completed"); expect(h.api.cancel).not.toHaveBeenCalled();
  });
  it("abstains without invented text or references", async () => {
    const h = harness(); h.send(...abstained); h.close(); await h.run.done;
    expect(h.latest().status).toBe("abstained"); expect(h.latest().parts).toEqual([]); expect(h.latest().answer).toBeUndefined();
  });
  it.each(["eof", "protocol"])("clears partial output before a slow cleanup acknowledgment (%s)", async failure => {
    const h = harness(); let settle!: () => void;
    h.api.cancel.mockImplementation(() => new Promise<void>(resolve => { settle = resolve; }));
    h.send(...normal.slice(0, 4));
    await vi.waitFor(() => expect(h.latest().parts).toHaveLength(1));
    if (failure === "eof") h.close(); else h.send({ ...normal[4], run_id: "other" });
    await vi.waitFor(() => expect(h.api.cancel).toHaveBeenCalled());
    expect(h.latest().status).toBe("error"); expect(h.latest().parts).toEqual([]); expect(h.latest().answer).toBeUndefined();
    settle(); await h.run.done;
  });
  it.each([1, 2, 3, 4, 5])("discards all partial results on EOF after %s events", async count => {
    const h = harness(); h.send(...normal.slice(0, count)); h.close(); await h.run.done;
    expect(h.latest().status).toBe("error"); expect(h.latest().parts).toEqual([]); expect(h.latest().answer).toBeUndefined();
    expect(h.api.cancel).toHaveBeenCalledWith(id);
  });
  it("cancels before ID delivery without aborting the header request", async () => {
    const h = harness(true); h.run.cancel();
    expect(h.latest().status).toBe("cancelling"); expect(h.api.cancel).not.toHaveBeenCalled();
    expect(h.api.start.mock.calls[0][1].aborted).toBe(false);
    h.headers(); h.send(control("run.cancelled", 1)); h.close(); await h.run.done;
    expect(h.api.cancel).toHaveBeenCalledExactlyOnceWith(id); expect(h.latest().status).toBe("cancelled");
  });
  it("suppresses bytes queued before cancel and repeated clicks send one request", async () => {
    const h = harness(); h.send(...normal); h.run.cancel(); h.run.cancel(); h.close(); await h.run.done;
    expect(h.views.every(v => v.parts.length === 0 && !v.answer)).toBe(true);
    expect(h.api.cancel).toHaveBeenCalledExactlyOnceWith(id);
    expect(h.latest().message).toContain("이미 종료");
  });
  it("clears displayed parts synchronously and cannot republish late completion", async () => {
    const h = harness(); h.send(...normal.slice(0, 4));
    await vi.waitFor(() => expect(h.latest().parts).toHaveLength(1));
    h.run.cancel(); const cancelledAt = h.views.length - 1;
    expect(h.latest().parts).toEqual([]); expect(h.latest().answer).toBeUndefined();
    h.send(...normal.slice(4)); h.close(); await h.run.done;
    expect(h.views.slice(cancelledAt).every(v => v.parts.length === 0 && !v.answer)).toBe(true);
  });
  it("handles completion/cancel race while awaiting clean EOF", async () => {
    const h = harness(); h.send(...normal);
    await vi.waitFor(() => expect(h.latest().status).toBe("finishing"));
    h.run.cancel(); h.close(); await h.run.done;
    expect(h.latest().status).toBe("cancelled"); expect(h.latest().parts).toEqual([]);
    const count = h.views.length; h.run.cancel(); expect(h.views).toHaveLength(count);
  });
  it("unmount/new question detaches publication and still cancels the old ID", async () => {
    const old = harness(true); const count = old.views.length; old.run.dispose();
    const fresh = harness(); fresh.send(...normal); fresh.close();
    old.headers(); old.send(...normal); old.close();
    await Promise.all([old.run.done, fresh.run.done]);
    expect(old.views).toHaveLength(count); expect(old.api.cancel).toHaveBeenCalledWith(id);
    expect(fresh.latest().status).toBe("completed");
  });
  it("discards invalidation immediately and follows the actual error", async () => {
    const h = harness(); h.send(...normal.slice(0, 4));
    await vi.waitFor(() => expect(h.latest().parts).toHaveLength(1));
    h.send(control("result.invalidated", 5, { reason_code: "result_unavailable" }));
    await vi.waitFor(() => expect(h.latest().parts).toEqual([]));
    expect(h.latest().answer).toBeUndefined();
    h.send(control("run.error", 6, { code: "dependency_unavailable", retryable: false })); h.close(); await h.run.done;
    expect(h.latest().status).toBe("error");
  });
  it("discards the graph when invalidation is followed by EOF without a terminal reason", async () => {
    const h = harness(); h.send(...normal.slice(0, 4), control("result.invalidated", 5, { reason_code: "result_unavailable" }));
    h.close(); await h.run.done;
    expect(h.latest()).toMatchObject({ status: "error", graphUnavailable: true, parts: [] });
  });
  it("does not claim confirmed cancellation from an HTTP acknowledgment alone", async () => {
    const h = harness(); h.send(normal[0]);
    await vi.waitFor(() => expect(h.latest().runId).toBe(id));
    h.run.cancel(); await vi.waitFor(() => expect(h.api.cancel).toHaveBeenCalled());
    expect(h.latest().status).toBe("cancelling");
    h.fail(); await h.run.done;
    expect(h.latest().status).toBe("error"); expect(h.latest().message).toContain("확인하지 못했습니다");
  });
  it("shows cancellation failure and allows a genuine terminal to settle it", async () => {
    const h = harness(); h.api.cancel.mockRejectedValue(new HttpError(503)); h.send(normal[0]);
    await vi.waitFor(() => expect(h.latest().runId).toBe(id)); h.run.cancel();
    await vi.waitFor(() => expect(h.latest().cancelError).toContain("취소 요청"));
    h.send(control("run.cancelled", 2)); h.close(); await h.run.done;
    expect(h.latest().status).toBe("cancelled"); expect(h.latest().cancelError).toBeUndefined();
  });
  it("reports both cancel failure and disconnected stream", async () => {
    const h = harness(); h.api.cancel.mockRejectedValue(new HttpError(404)); h.send(normal[0]);
    await vi.waitFor(() => expect(h.latest().runId).toBe(id)); h.run.cancel(); h.fail(); await h.run.done;
    expect(h.latest().status).toBe("error"); expect(h.latest().cancelError).toBeTruthy();
  });
  it("rejects a post-terminal event rather than keeping success", async () => {
    const h = harness(); h.send(...normal, control("run.cancelled", 7)); h.close(); await h.run.done;
    expect(h.latest().status).toBe("error"); expect(h.latest().parts).toEqual([]);
  });
  it("still validates late events after local cancellation", async () => {
    const h = harness(); h.run.cancel(); h.send({ ...normal[0], run_id: "other" }); h.close(); await h.run.done;
    expect(h.latest().status).toBe("error"); expect(h.latest().parts).toEqual([]);
  });
  it("fails and clears on network disconnect or timeout", async () => {
    const h = harness(); h.send(...normal.slice(0, 4));
    await vi.waitFor(() => expect(h.latest().parts).toHaveLength(1)); h.fail(); await h.run.done;
    expect(h.latest().status).toBe("error"); expect(h.latest().parts).toEqual([]);
    const views: View[] = [];
    const run = startRun("q", v => views.push(v), { start: (_q, signal) => new Promise((_resolve, reject) => signal.addEventListener("abort", () => reject(new Error()))), cancel: async () => {} }, 10);
    await run.done; expect(views.at(-1)?.message).toContain("시간이 초과");
  });
  it.each([401, 404, 429, 503])("surfaces HTTP %s without retry or fallback", async status => {
    const fetcher = vi.fn(async () => new Response('{"code":"safe"}', { status }));
    const views: View[] = []; const run = startRun("q", v => views.push(v), transport(fetcher)); await run.done;
    expect(views.at(-1)?.status).toBe("error"); expect(views.at(-1)?.parts).toEqual([]); expect(fetcher).toHaveBeenCalledTimes(1);
  });
  it.each([{}, { "X-AIMS-Run-ID": "../other", "Content-Type": "text/event-stream" }, { "X-AIMS-Run-ID": id, "Content-Type": "text/html" }])("rejects bad run headers (%#)", async headers => {
    const views: View[] = []; const cancel = vi.fn(async () => {});
    const run = startRun("q", v => views.push(v), { start: async () => new Response("", { headers: headers as HeadersInit }), cancel });
    await run.done; expect(views.at(-1)?.status).toBe("error"); expect(views.at(-1)?.parts).toEqual([]);
    expect(cancel).toHaveBeenCalledTimes(headers["X-AIMS-Run-ID"] === id ? 1 : 0);
  });
});

describe("HTTP request contract", () => {
  it("uses relative same-origin paths, fixed identity and validated cancel body", async () => {
    const fetcher = vi.fn<typeof fetch>(async () => new Response(JSON.stringify({ run_id: id, scope: "run", state: "cancel_requested" }), { status: 202, headers: { "Content-Type": "application/json" } }));
    const api = transport(fetcher); await api.start("question", new AbortController().signal); await api.cancel(id);
    expect(fetcher.mock.calls[0][0]).toBe("/experimental/agent/runs");
    expect(JSON.parse(fetcher.mock.calls[0][1]!.body as string)).toEqual({ protocol_version: "aims.agent.synthetic.v0", thread_id: "synthetic-thread", question: "question" });
    expect(fetcher.mock.calls[1][0]).toBe(`/experimental/agent/runs/${id}/cancel`);
    expect(fetcher.mock.calls[1][1]).toMatchObject({ method: "POST", redirect: "error", credentials: "same-origin", keepalive: true, body: '{"scope":"run"}' });
  });
  it.each(["{}", "{" , "x".repeat(1025)])("rejects invalid/oversized cancel response (%#)", async body => {
    const api = transport(async () => new Response(body, { status: 202, headers: { "Content-Type": "application/json" } }));
    await expect(api.cancel(id)).rejects.toThrow();
  });
});
