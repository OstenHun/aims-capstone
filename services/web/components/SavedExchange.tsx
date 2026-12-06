"use client";

import type { SavedMessage } from "../lib/private-runs";
import type { Answer, Citation } from "../lib/protocol";
import type { GraphSnapshot } from "../graph/snapshot";
import { SingleQuestionThread } from "./SingleQuestionThread";

export type HistoryGraph = { snapshot?: GraphSnapshot; onCitation(citation: Citation, answer: Answer): void };
function outcome(message: SavedMessage) {
  if (message.unavailable) return "현재 자료 버전에서 이 인용을 확인할 수 없습니다.";
  switch (message.state) {
    case "abstained":
      if (message.reason === "conflicting_evidence") return "근거가 서로 달라 답변을 보류했습니다.";
      if (message.reason === "partial_result_not_approved") return "확인한 자료가 불완전해 답변을 보류했습니다.";
      return "이 질문과 일치하는 합성 발췌를 찾지 못했습니다.";
    case "cancelled": return "실행을 취소했습니다.";
    case "interrupted": return "서버가 중단되어 답변을 마치지 못했습니다.";
    case "error": return "답변을 완료하지 못했습니다.";
    case "cancelling": return "취소를 확인하고 있습니다.";
    default: return "서버에서 답변을 준비하고 있습니다.";
  }
}
export function SavedExchange({ message, snapshot, onCitation }: HistoryGraph & { message: SavedMessage }) {
  const answer = message.answer;
  const generalChat = answer?.mode === "general_chat";
  return <article className="saved-exchange" aria-label="저장된 문답">
    <SingleQuestionThread submitted={message.question} submittedContext={answer && !generalChat ? undefined : null}
      snapshot={snapshot} onCitation={onCitation} generalChat={generalChat}
      view={{ status: answer ? "completed" : "idle", message: "", parts: answer?.parts ?? [], answer: answer ?? undefined }} />
    {answer && !generalChat && <details className="saved-citations">
      <summary>인용한 합성 원문 범위</summary>
      {answer.citations.map(c => <p key={c.evidence_id}>
        {c.source_id} · {c.source_version}<br />{c.locator.block_id} · {c.locator.start}–{c.locator.end}자 (끝 제외)
      </p>)}
    </details>}
    {!answer && <p className="panel-footnote">{outcome(message)}</p>}
  </article>;
}
