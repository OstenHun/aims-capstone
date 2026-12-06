import { type Answer, identifier, parseEvent, PROTOCOL, type RelatedDocument, requireValid, RETRIEVAL_PROTOCOL } from "./protocol";
import { advance, initialRun } from "./run-state";
import { SSEParser, StreamError } from "./sse";
import { HttpError, transport, type Transport } from "./transport";
import { answerMatchesSnapshot, type GraphContext, type GraphSnapshot } from "../graph/snapshot";

export type View = {
  status: "idle" | "connecting" | "answering" | "finishing" | "cancelling" | "completed" | "abstained" | "cancelled" | "error";
  message: string;
  parts: string[];
  answer?: Answer;
  runId?: string;
  cancelError?: string;
  graphUnavailable?: boolean;
  conversationUnavailable?: boolean;
  /** Nearby documents when there is no answer. */
  related?: RelatedDocument[];
};
export const idleView: View = { status: "idle", message: "질문을 입력하면 답변과 인용 근거를 함께 확인할 수 있습니다.", parts: [] };
export const busy = (view: View) => ["connecting", "answering", "finishing", "cancelling"].includes(view.status);

/** One handle owns one request. Cancelling suppresses publication synchronously,
 * but continues reading control events until a terminal and clean EOF arrive. */
export function startRun(question: string, publish: (view: View) => void, api: Transport = transport(), timeoutMs = 35000, context?: GraphContext, snapshot?: GraphSnapshot, threadId?: string) {
  let state = initialRun();
  let view: View = { status: "connecting", message: "근거를 찾고 있습니다.", parts: [] };
  let listener: ((view: View) => void) | undefined = publish;
  let runId: string | undefined;
  let suppressed = false;
  let finished = false;
  let cancelTask: Promise<void> | undefined;
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), timeoutMs);
  const emit = (patch: Partial<View>) => { view = { ...view, ...patch }; listener?.(view); };
  const requestCancel = () => {
    if (!runId || cancelTask) return;
    cancelTask = api.cancel(runId).catch(() => {
      emit({ cancelError: "취소 요청을 확인하지 못했습니다. 답변 표시는 중단했으며 서버 종료 여부는 확인 중입니다." });
    });
  };
  const cancel = () => {
    if (finished || suppressed) return;
    suppressed = true;
    emit({ status: "cancelling", message: "답변 표시를 중단했습니다. 실행 종료를 확인하고 있습니다.", answer: undefined, parts: [] });
    requestCancel();
  };

  const done = (async () => {
    let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
    emit({});
    try {
      const response = await api.start(question.trim(), abort.signal, context, threadId);
      // Capture the ID before validating other headers so malformed responses can be cancelled.
      const id = response.headers.get("x-aims-run-id");
      identifier(id);
      runId = id;
      emit({ runId });
      if (suppressed) requestCancel();
      requireValid(response.headers.get("content-type")?.split(";")[0].trim().toLowerCase() === "text/event-stream" && response.body);
      reader = response.body.getReader();
      const parser = new SSEParser(frame => {
        state = advance(state, parseEvent(frame, id, threadId ? RETRIEVAL_PROTOCOL : PROTOCOL));
        // In a conversation the selection only narrows the search; answers may cite documents beside it.
        if (state.answer && snapshot && !answerMatchesSnapshot(snapshot, state.answer, threadId ? undefined : context)) {
          emit({ graphUnavailable: true, answer: undefined, parts: [] });
          throw new StreamError();
        }
        if (state.terminal?.type === "run.error" && ["denied_or_unavailable", "invalid_generation", "invalid_provenance"].includes(state.terminal.payload.code)) emit({ graphUnavailable: true });
        if (state.phase === "invalidated" || state.terminal?.type === "run.error" || state.terminal?.type === "run.cancelled") {
          emit({ answer: undefined, parts: [], message: "답변을 사용할 수 없어 폐기했습니다. 실행 종료를 확인하고 있습니다." });
        } else if (!suppressed) {
          emit({ status: state.terminal ? "finishing" : state.answer ? "answering" : "connecting",
            message: state.terminal ? "응답 종료를 확인하고 있습니다." : state.answer ? "답변을 받고 있습니다. 완료 전에는 임시 결과입니다." : "근거를 찾고 있습니다.",
            answer: state.answer, parts: state.parts });
        }
      });
      let total = 0;
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        total += value.length;
        requireValid(total <= 524288);
        parser.push(value);
      }
      parser.finish();
      requireValid(state.terminal);
      await cancelTask;
      const terminal = state.terminal;
      if (terminal.type === "run.cancelled") {
        emit({ status: "cancelled", message: "실행이 취소되었습니다.", cancelError: undefined, answer: undefined, parts: [] });
      } else if (suppressed) {
        emit({ status: "cancelled", message: "답변 표시를 중단했습니다. 서버 실행은 이미 종료되었습니다.", cancelError: undefined, answer: undefined, parts: [] });
      } else if (terminal.type === "run.error") {
        emit({ status: "error", message: terminal.payload.code === "timeout" ? "응답 시간이 초과되어 답변을 폐기했습니다. 다시 질문해 주세요." : "Agent가 답변을 완료하지 못했습니다. 다시 질문해 주세요.", answer: undefined, parts: [] });
      } else if (terminal.payload.outcome === "abstained") {
        const messages = {
          no_evidence: "접근 가능한 근거에서 답을 찾지 못했습니다. 질문이나 선택 항목을 바꿔 주세요.",
          conflicting_evidence: "근거의 내용이 서로 충돌해 답변을 보류했습니다. 원문 검토가 필요합니다.",
          partial_result_not_approved: "조회 결과가 일부만 도착해 답변을 보류했습니다. 잠시 후 다시 질문해 주세요.",
        };
        const notice = state.notice;
        if (threadId) requireValid(notice);
        const message = notice?.status === "needs_clarification" ? notice.clarification_question!
          : notice?.status === "no_match" ? "일치하는 탐색 주제를 찾지 못했습니다. 프로젝트나 기술을 구체적으로 적어 주세요."
          : notice?.status === "no_results" ? "현재 탐색 범위에서 근거를 찾지 못했습니다. 질문을 바꿔 주세요."
          : messages[terminal.payload.reason_code!];
        emit({ status: "abstained", message, answer: undefined, parts: [], related: notice?.related ?? [] });
      } else emit({ status: "completed", message: "답변이 완료되었습니다." });
    } catch (error) {
      // Invalidation may be ordinary cancellation. If the stream disappears
      // before its terminal explains why, require fresh shared data.
      if (state.phase === "invalidated") emit({ graphUnavailable: true });
      const conversationUnavailable = Boolean(threadId) && error instanceof HttpError && error.status === 404;
      if (!conversationUnavailable && error instanceof HttpError && [401, 403, 404].includes(error.status)) {
        emit({ graphUnavailable: true });
      }
      // A failed stream revokes provisional output immediately, even if the
      // separate cancellation HTTP request takes its full timeout to settle.
      emit({ status: "error", answer: undefined, parts: [], conversationUnavailable, message: suppressed
        ? "답변 표시는 중단했습니다. 연결이 끝나 서버 취소 완료는 확인하지 못했습니다. 다시 질문할 수 있습니다."
        : abort.signal.aborted ? "응답 시간이 초과되어 답변을 폐기했습니다. 다시 질문해 주세요."
        : conversationUnavailable ? "탐색 대화를 찾을 수 없습니다. 새 대화를 열어 주세요."
        : error instanceof StreamError || error instanceof HttpError ? error.message
        : "연결이 끊겨 답변을 폐기했습니다. Agent 실행 상태를 확인하고 다시 질문해 주세요." });
      abort.abort();
      requestCancel();
      await cancelTask;
    } finally {
      finished = true;
      clearTimeout(timer);
      abort.abort();
      await reader?.cancel().catch(() => {});
      reader?.releaseLock();
    }
  })();
  return { cancel, done, dispose() { listener = undefined; cancel(); } };
}
