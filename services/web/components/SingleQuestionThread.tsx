"use client";

import { createContext, useContext, useMemo } from "react";
import { AssistantRuntimeProvider, MessagePrimitive, ThreadPrimitive, useAuiState, useExternalStoreRuntime, type ThreadMessageLike, type TextMessagePartComponent } from "@assistant-ui/react";
import type { Answer, Citation } from "../lib/protocol";
import { busy, type View } from "../lib/run";
import { citationTargets, type GraphSnapshot } from "../graph/snapshot";
import { notionPageId } from "../lib/notion";

type Props = { submitted: string; submittedContext?: string | null; view: View; snapshot?: GraphSnapshot; member?: boolean; generalChat?: boolean;
  onSubmit?(question: string): void; onCancel?(): void; onCitation(citation: Citation, answer: Answer): void };
const ThreadContext = createContext<Props | null>(null);
function useThread() { return useContext(ThreadContext)!; }
function UserMessage() {
  const { submittedContext } = useThread();
  return <MessagePrimitive.Root className="question-bubble"><span className="sr-only">내 질문: </span><MessagePrimitive.Parts />{submittedContext !== null && <small className="submitted-context">질문 맥락 · {submittedContext ?? "전체 합성 자료"}</small>}</MessagePrimitive.Root>;
}
const AnswerText: TextMessagePartComponent = ({ text }) => <p>{text}</p>;
function AssistantMessage() {
  const { view, snapshot, member, generalChat, onCitation } = useThread();
  const id = useAuiState(state => state.message.id);
  const index = Number(id.split(":").at(-1));
  // External-store reconciliation can lag a render. A cancelled/invalidated run must disappear immediately.
  if (!view.answer || index >= view.parts.length || id !== `${view.answer.answer_id}:${index}`) return null;
  return <MessagePrimitive.Root className="answer"><p className="eyebrow">{generalChat ? "일반 답변" : "AIMS 답변"} {view.status !== "completed" && "· 임시 결과"}</p><div className="answer-part">
    <MessagePrimitive.Parts components={{ Text: AnswerText }} />
    {!generalChat && <p className="part-references">인용: {view.answer?.claims[index]?.evidence_ids.map(evidenceId => {
      const citationIndex = view.answer?.citations.findIndex(item => item.evidence_id === evidenceId) ?? -1;
      const citation = view.answer?.citations[citationIndex];
      const label = member && citation ? `인용 ${citationIndex + 1}` : evidenceId;
      const buttonLabel = member ? `답변 ${label} 그래프에서 확인` : `답변 인용 ${index + 1}: ${evidenceId} 그래프에서 확인`;
      const canOpen = citation && (citationTargets(snapshot, view.answer, citation).length > 0 || (member && notionPageId(citation.source_id)));
      return canOpen ? <button className="inline-citation" type="button" key={evidenceId} aria-label={buttonLabel} onClick={() => onCitation(citation, view.answer!)}>{label} ↗</button> : <span key={evidenceId}>{label}</span>;
    })}</p>}
  </div></MessagePrimitive.Root>;
}
const components = { UserMessage, AssistantMessage };
export function SingleQuestionThread(props: Props) {
  const { submitted, view } = props;
  // Only the current run. The validated controller owns all lifecycle/EOF/cancellation semantics.
  const messages = useMemo<ThreadMessageLike[]>(() => submitted ? [
    { id: "current-question", role: "user", content: [{ type: "text", text: submitted }] },
    ...view.parts.map((text, index): ThreadMessageLike => ({ id: `${view.answer?.answer_id ?? "current"}:${index}`, role: "assistant", content: [{ type: "text", text }], status: view.status === "completed" ? { type: "complete", reason: "stop" } : { type: "running" } })),
  ] : [], [submitted, view.parts, view.answer?.answer_id, view.status]);
  const runtime = useExternalStoreRuntime({ messages, isRunning: busy(view), convertMessage: message => message,
    onNew: async message => { const text = message.content.filter(part => part.type === "text").map(part => part.text).join(""); if (text.trim()) props.onSubmit?.(text); },
    onCancel: props.onCancel ? async () => props.onCancel?.() : undefined,
  });
  return <ThreadContext.Provider value={props}><AssistantRuntimeProvider runtime={runtime}><ThreadPrimitive.Root className="single-question-thread" data-runtime="assistant-ui"><ThreadPrimitive.Messages components={components} /></ThreadPrimitive.Root></AssistantRuntimeProvider></ThreadContext.Provider>;
}
