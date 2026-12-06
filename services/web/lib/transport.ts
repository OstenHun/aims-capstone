import { identifier, PROTOCOL, RETRIEVAL_PROTOCOL, THREAD, validateCancel } from "./protocol";
import type { GraphContext } from "../graph/snapshot";

export class HttpError extends Error {
  constructor(public status: number) {
    const messages: Record<number, string> = {
      401: "접근을 확인할 수 없습니다. Agent와 화면을 같은 주소에서 열어 주세요.",
      404: "실행을 찾을 수 없거나 접근할 수 없습니다.",
      409: "이 대화의 이전 질문이 아직 끝나지 않았습니다. 잠시 후 다시 시도해 주세요.",
      429: "진행 중인 질문이 많습니다. 잠시 뒤 다시 질문해 주세요.",
      503: "Agent가 준비되지 않았습니다. 서버 상태를 확인하고 다시 시도해 주세요.",
    };
    super(messages[status] ?? `요청을 처리하지 못했습니다 (HTTP ${status}). 다시 시도해 주세요.`);
  }
}
/** fetch itself rejected: no response arrived (connection refused, DNS, offline). */
export class ServerUnreachableError extends Error {
  constructor(options?: ErrorOptions) { super("AIMS 서버에 연결하지 못했습니다.", options); }
}
/** The server did not answer (no response, no answer in time, or a gateway in front of it failed), as
 * opposed to refusing or failing one request. 503 is left out: the member map uses it for a stale page position. */
export function serverUnreachable(cause: unknown) {
  return cause instanceof ServerUnreachableError || (cause instanceof DOMException && cause.name === "TimeoutError")
    || (cause instanceof HttpError && (cause.status === 502 || cause.status === 504));
}
const RUNS = "/experimental/agent/runs";
export function transport(fetcher: typeof fetch = fetch) {
  return {
    async start(question: string, signal: AbortSignal, context?: GraphContext, threadId?: string) {
      const response = await fetcher(RUNS, {
        method: "POST", signal, credentials: "same-origin", redirect: "error", cache: "no-store",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        body: JSON.stringify({ protocol_version: threadId ? RETRIEVAL_PROTOCOL : PROTOCOL, thread_id: threadId ?? THREAD, question, ...(context ? { graph_context: context } : {}) }),
      });
      if (!response.ok) { await response.body?.cancel(); throw new HttpError(response.status); }
      return response;
    },
    async cancel(runId: string) {
      identifier(runId);
      const response = await fetcher(`${RUNS}/${encodeURIComponent(runId)}/cancel`, {
        method: "POST", signal: AbortSignal.timeout(5000), keepalive: true,
        credentials: "same-origin", redirect: "error", cache: "no-store",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ scope: "run" }),
      });
      if (!response.ok) { await response.body?.cancel(); throw new HttpError(response.status); }
      // Cancellation acknowledgments are tiny; reject an unbounded/malformed body.
      if (response.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/json" || !response.body) {
        await response.body?.cancel();
        throw new Error();
      }
      const reader = response.body.getReader();
      let size = 0;
      const chunks: Uint8Array[] = [];
      try {
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          size += value.length;
          if (size > 1024) throw new Error();
          chunks.push(value);
        }
        const data = new Uint8Array(size);
        let offset = 0;
        for (const chunk of chunks) { data.set(chunk, offset); offset += chunk.length; }
        validateCancel(JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(data)), runId, response.status);
      } finally { await reader.cancel().catch(() => {}); reader.releaseLock(); }
    },
  };
}
export type Transport = ReturnType<typeof transport>;

export async function createConversation(signal: AbortSignal): Promise<string> {
  const response = await fetch("/experimental/agent/conversations", {
    method: "POST", signal, credentials: "same-origin", redirect: "error", cache: "no-store",
  });
  if (response.status !== 201) { await response.body?.cancel(); throw new HttpError(response.status); }
  const value: unknown = await response.json();
  if (value === null || typeof value !== "object" || !("thread_id" in value)) throw new Error("Invalid conversation response");
  identifier(value.thread_id);
  return value.thread_id;
}
