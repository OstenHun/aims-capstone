"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";
import { busy, idleView, startRun, type View } from "../lib/run";
import type { Answer, Citation } from "../lib/protocol";
import { citationTargets, type GraphContext, type GraphSnapshot } from "../graph/snapshot";
import type { ReportOutcome } from "../lib/graph";
import type { GraphNodeData } from "../graph/types";
import { References } from "./References";
import { notionPageId } from "../lib/notion";
import { MemberCitationSource } from "./MemberCitationSource";
import { SingleQuestionThread } from "./SingleQuestionThread";
import Image from "next/image";

const example = "AMS에서 Thanos를 선택한 이유는?";

export type SummaryEvidence = { originId: string; edgeId: string } & (
  { status: "loading" | "failed" | "unavailable" } |
  { status: "opened"; document: GraphNodeData; citations: Citation[]; label: string }
);

type Props = { snapshot?: GraphSnapshot; mapSnapshot?: GraphSnapshot; mapEvidenceId?: string; context?: GraphContext; contextLabel?: string;
  /** The map selected the context itself while following an answer: not the reader's search scope. */
  contextFollowed?: boolean;
  member?: boolean; retrievalMode?: boolean; threadId?: string; conversationError?: boolean; graphPending: boolean; onNewConversation(): void;
  panel: "answer" | "details"; onPanel(panel: "answer" | "details"): void;
  onQuestion(): void;
  onClearContext(): void; onView(view: View): void; onCitation(citation: Citation, answer: Answer): void;
  /** Called once per finished answer; true when the map opened its first citation. */
  onAnswered?(answer: Answer): boolean;
  /** Opens a document on the map, for the documents offered when there is no answer. */
  onOpenDocument?(sourceId: string): void;
  summaryEvidence?: SummaryEvidence;
  onOpenSummarySource?(edgeId: string): void;
  onReturnToSummary?(): void;
  onReloadSummaryProject?(): void;
  detailFocus?: { sourceId?: string };
  /** Reports a project facet or point as wrong. */
  onReport?(id: string): Promise<ReportOutcome> };

// Shared run messages written for the synthetic demo, in the words members use.
const MEMBER_MESSAGES: Record<string, string> = {
  "Agent가 답변을 완료하지 못했습니다. 다시 질문해 주세요.": "답변을 끝내지 못했습니다. 다시 질문해 주세요.",
  "현재 탐색 범위에서 근거를 찾지 못했습니다. 질문을 바꿔 주세요.": "문서에서 근거를 찾지 못했습니다. 프로젝트 이름이나 문서에 나올 낱말을 넣어 다시 질문해 주세요.",
};
const memberMessage = (message: string) => MEMBER_MESSAGES[message] ?? message;
const REPORT_MESSAGES: Record<ReportOutcome, string> = {
  reported: "신고를 받았습니다. 다음 주 갱신 때 이 항목을 다시 만듭니다.",
  stale: "그사이 이 항목이 새로 만들어졌습니다. 프로젝트를 다시 열어 새 내용을 확인해 주세요.",
  unavailable: "이 서버에서는 아직 신고를 받지 않습니다.",
  failed: "신고를 보내지 못했습니다. 잠시 뒤 다시 눌러 주세요.",
};

export function AgentPanel({ snapshot, mapSnapshot = snapshot, mapEvidenceId, context, contextLabel, contextFollowed, member = false, retrievalMode, threadId, conversationError, graphPending, onNewConversation, panel, onPanel, onQuestion, onClearContext, onView, onCitation, onAnswered, onOpenDocument, onReport,
  summaryEvidence, onOpenSummarySource, onReturnToSummary, onReloadSummaryProject, detailFocus }: Props) {
  const [question, setQuestion] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [submittedContext, setSubmittedContext] = useState<string>();
  const [view, setView] = useState(idleView);
  const [pinnedEvidence, setPinnedEvidence] = useState<Citation>();
  const active = useRef<ReturnType<typeof startRun> | null>(null);
  const generation = useRef(0);
  const input = useRef<HTMLTextAreaElement>(null);
  const followed = useRef("");
  const status = useRef<HTMLParagraphElement>(null);
  const canFillExample = retrievalMode ? Boolean(threadId) && !view.conversationUnavailable && !busy(view) : Boolean(snapshot);
  const canSubmit = canFillExample && !graphPending;
  // D7: a member's question about the selected workspace, project or document searches it first.
  // A facet or point searches the documents it cites; the folded list, its project's documents.
  const memberScope = member && !contextFollowed && context?.kind === "node" && /^(board|project|notion|facet|point|docs):/.test(context.id) ? context : undefined;
  const questionContext = retrievalMode ? memberScope : context;
  const conversationLabel = member ? "Notion 문서 질문" : "합성 탐색 대화";
  const exampleQuestion = (questionContext ? snapshot?.context_question : snapshot?.example_question) ?? (member ? "아올다 내부망 WireGuard 신규 접속자는 어떻게 만들어?" : example);
  const length = Array.from(question.trim()).length;
  const selected = context?.kind === "node" ? mapSnapshot?.nodes.find(node => node.id === context.id) : mapSnapshot?.edges.find(edge => edge.id === context?.id);
  const connectedSources = mapSnapshot?.bindings.filter(binding => binding.targets.some(target => target.kind === context?.kind && target.id === context.id)).map(binding => binding.citation) ?? [];
  const focusedEvidence = pinnedEvidence && pinnedEvidence.evidence_id === mapEvidenceId && pinnedEvidence.source_id === context?.id;
  const sources = pinnedEvidence && (focusedEvidence || connectedSources.some(citation => citation.evidence_id === pinnedEvidence.evidence_id))
    ? [pinnedEvidence] : connectedSources;
  // D9: say where a member's question is searched, and what "그건" in a follow-up refers to.
  const previousTarget = member && view.status === "completed" && view.answer?.citations[0]
    ? mapSnapshot?.nodes.find(node => node.id === view.answer?.citations[0].source_id)?.label ?? "직전 답변의 문서" : undefined;
  // A project facet or point is a written summary whose sentences end with [n]: the numbered documents below.
  const summaryNode = member && selected && "kind" in selected && (selected.kind === "facet" || selected.kind === "point") ? selected : undefined;
  const summarySources = summaryNode ? (mapSnapshot?.edges ?? []).filter(edge => edge.type === "evidence" && edge.source === summaryNode.id)
    .map(edge => ({ id: edge.id, label: edge.label, title: mapSnapshot?.nodes.find(node => node.id === edge.target)?.label ?? "문서" })) : [];
  const openedEvidence = summaryEvidence?.status === "opened" ? summaryEvidence : undefined;
  const summaryEvidenceMessage = summaryEvidence?.status === "loading" ? "근거 문서를 불러오고 있습니다."
    : summaryEvidence?.status === "failed" ? "근거 문서를 열 수 없습니다. 같은 근거를 눌러 다시 시도하세요."
      : summaryEvidence?.status === "unavailable" ? "현재 항목에서 이 근거를 열 수 없습니다." : "";
  const recordHeading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (!detailFocus || panel !== "details" || document.activeElement?.matches("input, textarea")) return;
    const source = detailFocus.sourceId && document.getElementById(`summary-source-${detailFocus.sourceId}`);
    const target = source || recordHeading.current;
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: "nearest" });
  }, [detailFocus, panel]);
  // Keyed by node ID, which names the version shown: a rebuilt facet can be reported again.
  const [reports, setReports] = useState<Record<string, "sending" | ReportOutcome>>({});
  const reportable = summaryNode && !["아직 ", "기록 없음", "신고됨", "근거 문서가 바뀌어"].some(start => summaryNode.summary.startsWith(start));
  async function report(id: string) {
    if (!onReport) return;
    setReports(current => ({ ...current, [id]: "sending" }));
    const outcome = await onReport(id);
    setReports(current => ({ ...current, [id]: outcome }));
  }
  const related = focusedEvidence || view.answer?.citations.some(citation => citationTargets(mapSnapshot, view.answer, citation).some(target => target.kind === context?.kind && target.id === context.id));

  useEffect(() => () => { generation.current++; active.current?.dispose(); }, []);
  function showEvidence(citation: Citation, answer: Answer) {
    if (!citationTargets(mapSnapshot, answer, citation).length && !(member && notionPageId(citation.source_id))) return;
    setPinnedEvidence(citation); onCitation(citation, answer);
    if (!member) onPanel("details");
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    send(question);
  }
  function send(text: string) {
    const size = Array.from(text.trim()).length;
    if (!size || size > 1000 || !canSubmit) return;
    active.current?.dispose();
    const current = ++generation.current;
    setSubmitted(text.trim());
    setSubmittedContext(retrievalMode ? conversationLabel : contextLabel);
    setPinnedEvidence(undefined);
    onPanel("answer");
    onQuestion();
    active.current = startRun(text, next => {
      if (generation.current !== current) return;
      setView(next); onView(next);
      // The map follows the answer to its first citation, shown as the selected source like a click on it.
      if (next.status === "completed" && next.answer && followed.current !== next.answer.answer_id) {
        followed.current = next.answer.answer_id;
        if (onAnswered?.(next.answer)) setPinnedEvidence(next.answer.citations[0]);
      }
    }, undefined, undefined, questionContext, snapshot, threadId);
    status.current?.focus();
  }

  function reset() {
    generation.current++;
    active.current?.dispose();
    active.current = null;
    setSubmitted(""); setQuestion(""); setView(idleView);
    setSubmittedContext(undefined); setPinnedEvidence(undefined); onView(idleView);
    onPanel("answer");
    input.current?.focus();
  }

  return <aside className="agent-column" aria-label="Agent 답변과 인용">
        <section className="conversation" aria-labelledby="answer-heading">
          <div className="conversation-tabs" aria-label="오른쪽 패널 보기">
            <button type="button" className={panel === "answer" ? "panel-tab active" : "panel-tab secondary"} aria-pressed={panel === "answer"} onClick={() => onPanel("answer")}>답변</button>
            <button type="button" className={panel === "details" ? "panel-tab active" : "panel-tab secondary"} aria-pressed={panel === "details"} disabled={!selected} onClick={() => onPanel("details")}>상세</button>
            {selected && <button type="button" className="text-button clear-selection" onClick={onClearContext}>선택 해제</button>}
          </div>
          <div className="panel-scroll">
          <section className="answer-view" hidden={panel !== "answer"} aria-labelledby="answer-heading">
          <div className="panel-title"><h2 id="answer-heading">{member ? "Aolda에 물어보기" : "AMS의 기술 선택"}</h2></div>
          <div className="answer-area" aria-busy={busy(view)}>
            {!submitted ? <div className="welcome"><h3>어디서부터 찾을까요?</h3><p>지도의 기록을 따라가거나, 궁금한 내용을 질문해 보세요.</p><p className="example-label">이런 질문은 어때요?</p><button className="example" type="button" disabled={!canFillExample} onClick={() => { setQuestion(exampleQuestion); input.current?.focus(); }}>{exampleQuestion}<span aria-hidden="true">↗</span></button><p className="welcome-note">{retrievalMode ? "프로젝트나 기술을 질문하고 같은 대화에서 근거를 이어서 확인할 수 있습니다." : "Thanos 합성 예시를 지원합니다. 시안의 Fluentd·Docker 자료와 실제 운영 원문은 아직 연결하지 않았습니다."}</p></div> : <SingleQuestionThread submitted={submitted} submittedContext={submittedContext} view={view} snapshot={snapshot} member={member} onSubmit={send} onCancel={() => active.current?.cancel()} onCitation={showEvidence} />}
          </div>
          <References answer={view.answer} visibleParts={view.parts.length} snapshot={mapSnapshot} member={member} onCitation={showEvidence} />
          </section>
          <section className="record-details" hidden={panel !== "details"} aria-labelledby="record-heading">
            {openedEvidence ? <>
              <p className="eyebrow">{selected?.label} · {openedEvidence.label}</p>
              <h2 id="record-heading" ref={recordHeading} tabIndex={-1}>{openedEvidence.document.label}</h2>
              <button className="secondary summary-evidence-return" type="button" onClick={onReturnToSummary}>← 항목 요약으로 돌아가기</button>
              <p className="detail-label">문서 개요</p>
              <p>{openedEvidence.document.summary}</p>
              <p className="detail-label">인용 위치</p>
              {openedEvidence.citations.length ? openedEvidence.citations.map((citation, index) =>
                <article className="detail-source" key={citation.evidence_id}>
                  <MemberCitationSource citation={citation} index={openedEvidence.citations.length > 1 ? index + 1 : undefined} />
                </article>
              ) : <p className="muted">현재 발행본에서 인용 위치를 확인할 수 없습니다.</p>}
            </> : <>
            <p className="eyebrow">{member ? "선택한 항목 · Notion 문서" : `선택한 ${context?.kind === "edge" ? "관계" : "기록"} · 합성 자료`}</p>
            <h2 id="record-heading" ref={recordHeading} tabIndex={-1}>{selected?.label ?? "선택한 기록이 없습니다"}</h2>
            <p className="detail-label">{!member ? "자료 요약 · 원문 인용 아님" : context?.id.startsWith("notion:") && sources.length ? "요약 · 원문은 아래 Notion 링크에서" : "요약"}</p>
            <p>{selected && "summary" in selected ? selected.summary : selected && "source" in selected ? `${mapSnapshot?.nodes.find(node => node.id === selected.source)?.label} → ${mapSnapshot?.nodes.find(node => node.id === selected.target)?.label}` : (member ? "지도에서 문서나 프로젝트를 골라 주세요." : "지도에서 기록을 선택해 주세요.")}</p>
            {submitted && <div className="detail-question"><small>현재 답변의 질문</small><p>{submitted}</p><p className="detail-relation">{!view.answer ? "아직 확인된 답변이 없습니다." : related ? "현재 답변의 근거와 연결된 기록입니다." : "현재 답변의 근거와 직접 연결되지 않은 기록입니다."}</p></div>}
            {summaryNode ? <>
              <p className="detail-label">{summarySources.length ? "근거 문서 · 요약 끝의 [n]과 같은 번호" : "근거 문서"}</p>
              {summarySources.length ? <ul className="summary-sources">{summarySources.map(source => <li key={source.id}>
                <button id={`summary-source-${source.id}`} type="button" className="text-button"
                  onClick={() => onOpenSummarySource?.(source.id)}>{source.label} · {source.title}</button></li>)}</ul>
                : <p className="muted">{mapSnapshot?.nodes.some(node => node.id.startsWith("docs:")) || ["아직 ", "기록 없음", "근거 문서가 바뀌어"].some(start => summaryNode.summary.startsWith(start))
                  ? "이 항목에 연결된 근거 문서가 없습니다." : "문서 목록을 접으면 이 항목의 근거 문서와 연결선이 보입니다."}</p>}
              <p className={summaryEvidenceMessage ? "muted" : "sr-only"} role="status">{summaryEvidenceMessage}</p>
              {summaryEvidence?.status === "unavailable" && <div>
                <button className="text-button" type="button" onClick={onReloadSummaryProject}>프로젝트 다시 열기</button>
              </div>}
              <p className="detail-limit">노드 생성 Agent가 매주 Notion 기록을 읽고 쓴 요약입니다. 문장마다 (결과)·(계획)·(제안)을 붙이고, 원문에 있는 구절만 근거로 썼습니다.</p>
              {onReport && reportable && <div className="evidence-actions"><button className="secondary" type="button" disabled={reports[summaryNode.id] !== undefined && reports[summaryNode.id] !== "failed"}
                onClick={() => void report(summaryNode.id)}>{reports[summaryNode.id] === "reported" ? "신고했습니다" : "틀린 내용 신고"}</button></div>}
              {reports[summaryNode.id] && reports[summaryNode.id] !== "sending" && <p className="muted" role="status">{REPORT_MESSAGES[reports[summaryNode.id] as ReportOutcome]}</p>}
            </> : <>
            <p className="detail-label">연결된 출처</p>
            {sources.length ? sources.map(citation => (
              <article className="detail-source" key={citation.evidence_id}>
                {member ? <MemberCitationSource citation={citation} /> : <>
                  <strong>{`E${(snapshot?.bindings.findIndex(binding => binding.citation.evidence_id === citation.evidence_id) ?? -1) + 1}`} · {citation.evidence_id}</strong>
                  <p>{citation.source_id}</p><p>{citation.source_version}</p>
                  <p>{citation.locator.block_id} · {citation.locator.start}–{citation.locator.end}</p>
                </>}
              </article>
            )) : <p className="muted">이 기록에 연결된 출처가 없습니다.</p>}
            </>}
            {!member && <p className="detail-limit">원문 제목·발췌·URL은 미연결입니다. 위 내용은 서버의 합성 노드 요약이며 실제 운영·선정 결과를 입증하지 않습니다.</p>}
            <div className="evidence-actions">{!member && <button className="secondary" type="button" disabled>원문 미연결</button>}<button type="button" onClick={() => onPanel("answer")}>대화로 돌아가기</button></div>
            </>}
          </section>
          </div>
          <p ref={status} tabIndex={-1} role="status" aria-live="polite" aria-atomic="true" className={`status ${view.status}`} data-status={view.status}>{member ? memberMessage(view.message) : view.message}</p>
          {member && view.status === "abstained" && Boolean(view.related?.length) && <section className="related-documents" aria-label="관련 있을 수 있는 문서">
            <p className="eyebrow">관련 있을 수 있는 문서</p>
            <ul>{view.related!.map(item => <li key={item.source_id}><button type="button" className="text-button" onClick={() => onOpenDocument?.(item.source_id)}>{item.title}</button></li>)}</ul>
          </section>}
          {conversationError && <p role="alert" className="error">탐색 대화를 시작하지 못했습니다. 탐색 모드가 설정된 서버인지 확인하고 새 대화를 열어 주세요.</p>}
          {view.cancelError && <p role="alert" className="error">{view.cancelError}</p>}
          <form onSubmit={submit} className="composer">
            <div className="question-context" data-context={questionContext?.id ?? ""}><span>{member ? (memberScope ? `찾는 범위 · 「${contextLabel}」 먼저, 없으면 볼 수 있는 문서 전체`
              : previousTarget ? `찾는 범위 · 볼 수 있는 Notion 문서 전체 · 후속 질문은 「${previousTarget}」에서` : "찾는 범위 · 볼 수 있는 Notion 문서 전체")
              : questionContext ? `다음 질문 맥락 · ${contextLabel}` : retrievalMode ? `${conversationLabel} · 이전 질문과 연결` : "전체 합성 자료에서 질문"}</span>{questionContext && <button type="button" className="text-button" onClick={onClearContext}>{member ? "범위 해제" : "맥락 해제"}</button>}</div>
            {questionContext && !member && <button className="text-button context-example" type="button" onClick={() => { setQuestion(exampleQuestion); input.current?.focus(); }}>선택한 항목의 근거 질문하기 ↗</button>}
            <label className="sr-only" htmlFor="question">질문</label>
            <textarea ref={input} id="question" rows={2} value={question} aria-describedby="question-help" placeholder={member ? "Notion 문서 내용으로 질문하세요" : questionContext ? "선택한 기록에 이어서 질문하세요" : "Aolda 지식에 질문하세요"} onChange={event => setQuestion(event.target.value)} onKeyDown={event => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); }
            }} />
            <div className="composer-bottom"><p id="question-help">Enter 전송 · Shift+Enter 줄바꿈 <span className={length > 1000 ? "error" : ""}>{length}/1000</span></p><div className="actions">
              {busy(view) && <button type="button" className="secondary" disabled={view.status === "cancelling"} onClick={() => { active.current?.cancel(); status.current?.focus(); }}>전체 취소</button>}
              <button type="submit" className="send-button" aria-label={busy(view) ? "새 질문 전송" : "질문 보내기"} disabled={!length || length > 1000 || !canSubmit}><Image src="/design/send.svg" alt="" width={20} height={20} unoptimized /></button>
            </div></div>
          </form>
          <div className="panel-footer"><p className="panel-footnote">{member ? "답변은 Notion 문서에서 찾은 구간으로만 쓰고, 문장마다 근거 문서를 붙입니다." : retrievalMode ? "현재 질문 표시 · 서버에서 탐색 경로만 유지" : "현재 질문 하나 · 기록은 저장하지 않습니다."}</p><button type="button" className="text-button" onClick={retrievalMode ? onNewConversation : reset}>{retrievalMode ? "새 대화" : "새 질문"}</button></div>
        </section>
  </aside>;
}
