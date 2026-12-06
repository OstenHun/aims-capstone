"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { Answer, Citation } from "../lib/protocol";
import type { Appearance, Selection } from "../graph/types";
import { citationTargets, type GraphSnapshot } from "../graph/snapshot";
import { openMemberProject } from "../graph/presentation";
import { loadGraph, loadMemberView, reportMemberNode, type MemberView, type ReportOutcome } from "../lib/graph";
import { notionPageId } from "../lib/notion";
import { busy } from "../lib/run";
import { SampleRecords } from "../lib/sample-records";
import { loadWorkspaceMode, type ConversationMode, type WorkspaceMode, type WorkspaceStatus } from "../lib/workspace-mode";
import { createConversation, HttpError, serverUnreachable } from "../lib/transport";
import { AgentPanel, type SummaryEvidence } from "./AgentPanel";
import { ConversationPanel } from "./ConversationPanel";
import { GraphPanel, type GraphPanelControls } from "./GraphPanel";
import Image from "next/image";

function subscribeToLocation(update: () => void) {
  window.addEventListener("popstate", update);
  return () => window.removeEventListener("popstate", update);
}

export function AgentWorkspace({ privateThreads = false }: { privateThreads?: boolean }) {
  const demoSearch = useSyncExternalStore(subscribeToLocation,
    () => new URLSearchParams(window.location.search).get("retrieval") === "1", () => false);
  const [status, setStatus] = useState<WorkspaceStatus | "unavailable">();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    loadWorkspaceMode(abort.signal)
      .then(next => {
        if (!abort.signal.aborted) setStatus(current => {
          // A server switch must not unmount a private editor with an unsaved draft.
          if (typeof current === "object" && current.workspace === "private-drafts" && next.workspace !== current.workspace) {
            return { ...current, answerMode: "disabled" };
          }
          return next;
        });
      })
      .catch(() => {
        if (!abort.signal.aborted) setStatus(current => typeof current === "object" && current.workspace === "private-drafts"
          ? { ...current, answerMode: "unknown" } : "unavailable");
      });
    return () => abort.abort();
  }, [attempt]);
  const server = typeof status === "object" ? status.workspace : status;
  const privateMode = privateThreads && server !== "member";
  const retrievalMode = !privateMode && (server === "member" || demoSearch);
  const mode = privateMode ? "private" : retrievalMode ? "retrieval" : "single";
  return <Workspace key={`${server}:${mode}`} privateThreads={privateMode} retrievalMode={retrievalMode} server={server}
    answerMode={typeof status === "object" ? status.answerMode : "checking"}
    sampleRecords={typeof status === "object" && status.sampleRecords === true}
    onCheckMode={() => {
      setStatus(current => typeof current === "object" ? { ...current, answerMode: "checking" } : current);
      setAttempt(current => current + 1);
    }}
    onReconnect={() => { setStatus(undefined); setAttempt(current => current + 1); }} />;
}

type WorkspaceProps = {
  privateThreads: boolean; retrievalMode: boolean; server?: WorkspaceMode | "unavailable"; answerMode: ConversationMode;
  sampleRecords?: boolean; onCheckMode(): void; onReconnect(): void;
};
// An opened member view: one project's page of documents, possibly focused on one document.
type ProjectPage = { id: string; cursor?: string; next?: string; newer: boolean };
// How often an open, visible map asks whether Notion changes reached the library.
const MAP_REFRESH_MS = 60_000;
const SERVER_UNREACHABLE = "AIMS 서버에 연결하지 못했습니다. 연결을 확인한 뒤 다시 눌러 주세요.";
const REFRESH_APPLIED = "Notion에서 바뀐 내용을 지도에 반영했습니다.";
const REFRESH_UNREACHABLE = "AIMS 서버에 연결하지 못해 지도가 최신이 아닐 수 있습니다. 연결되면 다시 확인합니다.";
type OpenedDocument = { snapshot: GraphSnapshot; node: Selection; path: Selection[]; evidenceId?: string;
  beforeCitation?: OpenedDocument; restored?: boolean; project?: ProjectPage };

function Workspace({ privateThreads, retrievalMode, server, answerMode, sampleRecords = false, onCheckMode, onReconnect }: WorkspaceProps) {
  const connected = server !== undefined && server !== "unavailable";
  const member = server === "member";
  const [appearance, setAppearance] = useState<Appearance>("light");
  const [panel, setPanel] = useState<"answer" | "details">("answer");
  const [snapshot, setSnapshot] = useState<GraphSnapshot>();
  const [openedDocument, setOpenedDocument] = useState<OpenedDocument>();
  const [summaryEvidence, setSummaryEvidence] = useState<SummaryEvidence & { generation: string }>();
  const [detailFocus, setDetailFocus] = useState<{ sourceId?: string }>();
  const [projectFocusRequest, setProjectFocusRequest] = useState(0);
  const [documentFeedback, setDocumentFeedback] = useState("");
  // Kept apart from click notices so that neither a click nor its notice hides the warning.
  const [mapStale, setMapStale] = useState(false);
  const [selection, setSelection] = useState<Selection | null>(null);
  // The map selected this itself while following an answer; it is not the reader's search scope.
  const [followedSelection, setFollowedSelection] = useState(false);
  const [graphError, setGraphError] = useState("");
  const [checkingGraph, setCheckingGraph] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [threadId, setThreadId] = useState<string>();
  const [conversationError, setConversationError] = useState(false);
  const [conversationAttempt, setConversationAttempt] = useState(0);
  const epoch = useRef(0);
  const graph = useRef<GraphPanelControls>(null);
  const focusedAnswer = useRef("");
  const allowQuestionFocus = useRef(false);
  const pendingGraph = useRef<AbortController | null>(null);
  const pendingDocument = useRef<AbortController | null>(null);
  const savedDocument = useRef<OpenedDocument | undefined>(undefined);
  // D4: a user action bumps the navigation count, so an in-flight map refresh does not overwrite it.
  const navigation = useRef(0);
  // D7: where the reader stood when asking, so a finished answer moves the map only if they did not.
  const questionNavigation = useRef(0);
  const keepAnswerPanel = useRef("");
  // Map moves the reader made (drag, zoom, keys, search), and how many there were when they asked.
  const userMoves = useRef(0);
  const questionMoves = useRef(0); // the document an answer is opening, kept in the answer tab
  const refreshAbort = useRef<AbortController | undefined>(undefined);
  const runBusy = useRef(false);
  const citationOpen = useRef(false);
  const cancelDocument = useCallback(() => {
    pendingDocument.current?.abort();
    setDocumentFeedback("");
    setSummaryEvidence(current => current?.status === "loading" ? undefined : current);
  }, []);
  const hideGraph = useCallback((message: string) => {
    // A map refresh already in flight must not bring back what was just hidden.
    navigation.current++; refreshAbort.current?.abort();
    pendingGraph.current?.abort();
    cancelDocument();
    savedDocument.current = undefined;
    setCheckingGraph(false);
    setSnapshot(undefined);
    setOpenedDocument(undefined);
    setSummaryEvidence(undefined);
    setSelection(null);
    setGraphError(message);
  }, [cancelDocument]);
  const hideUnauthorizedGraph = useCallback(() => {
    hideGraph(member ? "지도를 볼 권한을 확인하지 못했습니다. 다시 불러와 주세요." : "공유 자료에 접근할 수 없습니다. 자료를 다시 불러와 주세요.");
  }, [hideGraph, member]);
  useEffect(() => {
    if (!connected) return;
    const abort = new AbortController();
    pendingGraph.current = abort;
    loadGraph(abort.signal, fetch, member).then(result => { if (!abort.signal.aborted) setSnapshot(result); }).catch(() => {
      if (!abort.signal.aborted) setGraphError(member ? "지도를 불러오지 못했습니다. 잠시 뒤 다시 불러와 주세요." : "공유 자료를 불러오지 못했습니다. 접근 권한과 서버 연결을 확인한 뒤 다시 시도하세요.");
    });
    return () => abort.abort();
  }, [attempt, connected, member]);
  useEffect(() => {
    if (!connected || !retrievalMode) return;
    const abort = new AbortController();
    createConversation(AbortSignal.any([abort.signal, AbortSignal.timeout(5000)]))
      .then(id => { if (!abort.signal.aborted) setThreadId(id); })
      .catch(cause => {
        if (abort.signal.aborted) return;
        setConversationError(true);
        if (cause instanceof HttpError && cause.status === 401) {
          hideUnauthorizedGraph();
        }
      });
    return () => abort.abort();
  }, [attempt, conversationAttempt, retrievalMode, hideUnauthorizedGraph, connected]);
  function newConversation() {
    cancelDocument();
    setSummaryEvidence(undefined);
    setDetailFocus(undefined);
    navigation.current++; runBusy.current = false; citationOpen.current = false;
    // A citation opened from the previous answer no longer holds the map.
    setOpenedDocument(previous => previous?.evidenceId ? { ...previous, evidenceId: undefined, beforeCitation: undefined, restored: true } : previous);
    setThreadId(undefined);
    setConversationError(false);
    setPanel("answer");
    graph.current?.clearCitation();
    setConversationAttempt(current => current + 1);
  }
  function reload() {
    navigation.current++; runBusy.current = false; citationOpen.current = false;
    refreshAbort.current?.abort();
    pendingGraph.current?.abort();
    cancelDocument();
    savedDocument.current = undefined;
    setOpenedDocument(undefined);
    setSummaryEvidence(undefined);
    setDetailFocus(undefined);
    setSnapshot(undefined); setSelection(null); setGraphError(""); setMapStale(false);
    setCheckingGraph(false);
    setThreadId(undefined); setConversationError(false);
    // Remount disposes the previous run before its result can be reused with a new graph.
    setAttempt(++epoch.current);
  }
  function checkGraphAccess(previous?: GraphSnapshot) {
    pendingGraph.current?.abort();
    cancelDocument();
    savedDocument.current = undefined;
    setOpenedDocument(undefined);
    setSummaryEvidence(undefined);
    const abort = new AbortController();
    pendingGraph.current = abort;
    setCheckingGraph(true);
    loadGraph(abort.signal, fetch, member).then(next => {
      if (abort.signal.aborted) return;
      setSnapshot(next); setMapStale(false);
      if (next.dataset_id !== previous?.dataset_id || next.generation !== previous?.generation) setSelection(null);
      setGraphError("");
    }).catch(cause => {
      if (abort.signal.aborted) return;
      setSnapshot(undefined);
      setSelection(null);
      setGraphError(member ? (serverUnreachable(cause) ? "AIMS 서버에 연결하지 못했습니다. 연결을 확인한 뒤 다시 불러와 주세요."
        : "지도를 볼 권한을 확인하지 못했습니다. 다시 불러와 주세요.") : "공유 자료에 접근할 수 없습니다. 자료를 다시 불러와 주세요.");
    }).finally(() => {
      if (!abort.signal.aborted) setCheckingGraph(false);
    });
  }
  useEffect(() => () => { pendingGraph.current?.abort(); pendingDocument.current?.abort(); }, []);
  useEffect(() => {
    if (!openedDocument || openedDocument.restored) return;
    if (openedDocument.evidenceId) graph.current?.showCitation(openedDocument.path, openedDocument.evidenceId);
    else graph.current?.focusDocument(openedDocument.node);
  }, [openedDocument]);
  const visibleSnapshot = checkingGraph ? undefined : snapshot;
  const mapSnapshot = visibleSnapshot && (openedDocument?.snapshot ?? visibleSnapshot);
  const selected = selection?.kind === "node" ? mapSnapshot?.nodes.find(node => node.id === selection.id) : mapSnapshot?.edges.find(edge => edge.id === selection?.id);
  const shownSummaryEvidence = summaryEvidence && summaryEvidence.originId === selected?.id &&
    summaryEvidence.generation === mapSnapshot?.generation
    ? summaryEvidence : undefined;
  function select(next: Selection | null) {
    cancelDocument();
    setSummaryEvidence(undefined);
    setDetailFocus(undefined);
    navigation.current++;
    allowQuestionFocus.current = false; setSelection(next);
    // Following an answer selects its document but keeps the answer in view.
    const followed = Boolean(next && next.id === keepAnswerPanel.current);
    setFollowedSelection(followed);
    setPanel(next && !followed ? "details" : "answer");
    keepAnswerPanel.current = "";
  }
  /** Opens a member answer's first cited document, unless the reader moved since asking. */
  function followAnswer(answer: Answer) {
    if (navigation.current !== questionNavigation.current || !answer.citations.length) return false;
    keepAnswerPanel.current = answer.citations[0].source_id;
    showCitation(answer.citations[0], answer);
    return true;
  }
  function closeDocument() {
    cancelDocument();
    if (!openedDocument) return false;
    setOpenedDocument(undefined);
    return true;
  }
  async function requestMemberView(view: MemberView, loading: string, failed: string) {
    const isFacetSource = "facet_source" in view && Boolean(view.facet_source);
    navigation.current++;
    if (!isFacetSource) setSummaryEvidence(current => current?.status === "loading" ? undefined : current);
    pendingDocument.current?.abort();
    const abort = new AbortController();
    pendingDocument.current = abort;
    setDocumentFeedback(loading);
    try {
      // undefined: nothing more to do (replaced by a newer request, access denied, or the server
      // unreachable with the notice already shown); null: this request failed and may be retried.
      let result = await loadMemberView(abort.signal, view);
      if (abort.signal.aborted) return undefined;
      // Answers are checked against the base map's generation; keep both on one library version.
      // A summary evidence view is read in place. Its authorized locator is independent of unrelated
      // library updates, and this view does not replace the displayed graph.
      if (!isFacetSource && result.snapshot.generation !== snapshot?.generation) {
        const base = await loadGraph(abort.signal, fetch, true);
        if (base.generation !== result.snapshot.generation) result = await loadMemberView(abort.signal, view);
        if (abort.signal.aborted || base.generation !== result.snapshot.generation) return abort.signal.aborted ? undefined : null;
        setSnapshot(base);
        // With no workspace or project open, the base map is what the reader sees.
        if (!openedDocument) setMapStale(false);
      }
      return abort.signal.aborted ? undefined : result;
    } catch (cause) {
      if (abort.signal.aborted) return undefined;
      if (cause instanceof HttpError && (cause.status === 401 || cause.status === 403)) { hideUnauthorizedGraph(); return undefined; }
      if (serverUnreachable(cause)) { setDocumentFeedback(SERVER_UNREACHABLE); return undefined; }
      setDocumentFeedback(failed);
      return null;
    } finally {
      if (pendingDocument.current === abort) pendingDocument.current = null;
    }
  }
  /** Opens a workspace (its projects) or a project (a page of its documents). */
  async function openNode(id: string, cursor?: string, focusProject = false) {
    const board = id.startsWith("board:");
    // "docs:<project>" unfolds a development project's document list below its facets.
    const listing = id.startsWith("docs:");
    const result = await requestMemberView({ expand: id, document_cursor: cursor },
      board ? "활동 공간의 프로젝트를 불러오고 있습니다." : listing ? "프로젝트 문서를 불러오고 있습니다." : "프로젝트를 불러오고 있습니다.",
      "목록을 불러오지 못했습니다. 다시 눌러 주세요.");
    if (!result) {
      // The next page's first document may have left the list; reopen from the newest page.
      // A request replaced by another navigation (undefined) is not a stale cursor.
      if (result === null && cursor !== undefined && latestSnapshot.current) {
        void openNode(id);
        setDocumentFeedback("문서 목록이 바뀌어 최신 문서부터 다시 보여 드립니다.");
      }
      return;
    }
    const shown = board ? result.snapshot.edges.some(edge => edge.type === "includes" && edge.source === id)
      : result.snapshot.nodes.some(item => item.kind === "project" && item.id === (listing ? id.slice("docs:".length) : id));
    if (!shown) {
      setDocumentFeedback(board ? "이 활동 공간에는 아직 수집한 문서가 없습니다." : "이 프로젝트의 문서를 찾지 못했습니다. 자료를 새로고침해 주세요.");
      return;
    }
    // The list changed between pages: start again from the newest documents instead of mixing lists.
    if (cursor !== undefined && result.snapshot.generation !== openedDocument?.snapshot.generation) {
      void openNode(id);
      setDocumentFeedback("문서 목록이 바뀌어 최신 문서부터 다시 보여 드립니다.");
      return;
    }
    const node: Selection = { kind: "node", id: listing ? id.slice("docs:".length) : id };
    // Opening another view ends any citation highlight, so automatic refresh may resume.
    citationOpen.current = false;
    graph.current?.clearCitation();
    // The view shown now is the server's current one.
    setMapStale(false);
    // The reader opened this themselves: it is their search scope again.
    setFollowedSelection(false);
    setOpenedDocument({ snapshot: result.snapshot, node, path: [], restored: true,
      project: board ? undefined : { id, cursor, next: result.next, newer: cursor !== undefined } });
    setSummaryEvidence(undefined);
    setDetailFocus(undefined);
    setSelection(node);
    setDocumentFeedback("");
    if (focusProject) setProjectFocusRequest(request => request + 1);
  }
  /** A reader marks a facet or point as wrong. The map shows it as reported when the project is opened again. */
  async function reportNode(id: string): Promise<ReportOutcome> {
    try {
      return await reportMemberNode(new AbortController().signal, id);
    } catch (cause) {
      if (cause instanceof HttpError && (cause.status === 401 || cause.status === 403)) hideUnauthorizedGraph();
      return "failed";
    }
  }
  async function openDocument(sourceId: string, citation?: Citation) {
    const documentId = notionPageId(sourceId);
    // A document that does not open leaves no answer-following state behind for the next click.
    if (!documentId) { keepAnswerPanel.current = ""; return; }
    setSummaryEvidence(undefined);
    const result = await requestMemberView({ document_id: documentId, source_version: citation?.source_version },
      "문서 지도를 불러오고 있습니다.", "문서 지도를 불러오지 못했습니다. 다시 시도하세요.");
    if (!result) { keepAnswerPanel.current = ""; return; }
    // The reader moved the map while an answer's document was loading: leave their view as it is.
    if (keepAnswerPanel.current === sourceId && userMoves.current !== questionMoves.current) {
      keepAnswerPanel.current = "";
      setDocumentFeedback("");
      return;
    }
    const edge = result.snapshot.edges.find(item => item.type === "contains" && item.target === sourceId);
    if (!edge || !result.snapshot.nodes.some(item => item.kind === "document" && item.id === sourceId)) {
      keepAnswerPanel.current = "";
      setDocumentFeedback("현재 발행된 자료에서 이 문서를 열 수 없습니다.");
      return;
    }
    const node: Selection = { kind: "node", id: sourceId };
    if (citation) graph.current?.prepareCitation();
    else citationOpen.current = false;
    // The page around a cited document may not be the newest one, so offer the newest page too.
    // Pages of a cited document's project are its document list ("docs:"), not its facets.
    const project = { id: "docs:" + edge.source, next: result.next, newer: true };
    setMapStale(false);
    setOpenedDocument(previous => ({ snapshot: result.snapshot, node, path: [node, { kind: "edge", id: edge.id }], project,
      evidenceId: citation?.evidence_id, beforeCitation: citation ? (previous?.evidenceId ? previous.beforeCitation : previous) : undefined }));
    setDocumentFeedback("");
  }
  async function openSummarySource(edgeId: string) {
    if (!mapSnapshot || !selected) return;
    const edge = mapSnapshot.edges.find(item => item.id === edgeId && item.type === "evidence" && item.source === selected.id);
    const documentId = edge && notionPageId(edge.target);
    if (!edge || !documentId) return;
    const pending = { originId: selected.id, edgeId, generation: mapSnapshot.generation, status: "loading" } as const;
    setSummaryEvidence(pending);
    const result = await requestMemberView({ document_id: documentId, facet_source: selected.id }, "", "");
    const document = result?.snapshot.nodes.find(node => node.id === edge.target && node.kind === "document");
    const citations = result?.snapshot.bindings.filter(binding => binding.citation.source_id === edge.target &&
      binding.targets.some(target => target.kind === "node" && target.id === edge.target)).map(binding => binding.citation) ?? [];
    setSummaryEvidence(current => current !== pending ? current : document
      ? { ...pending, status: "opened", document, citations, label: edge.label }
      : { ...pending, status: result ? "unavailable" : "failed" });
    if (document) setDetailFocus({});
  }
  const latestSnapshot = useRef(snapshot);
  useEffect(() => { latestSnapshot.current = snapshot; }, [snapshot]);
  /** A saved view from an older library version is read again by its node instead of shown as it was. */
  function reopenIfStale(previous?: OpenedDocument): boolean {
    if (!previous || !snapshot || previous.snapshot.generation === snapshot.generation) return false;
    const documentId = notionPageId(previous.node.id);
    setOpenedDocument(undefined);
    // After the caller's own selection change, which cancels pending map requests.
    queueMicrotask(() => {
      if (documentId) void openDocument(previous.node.id);
      else void openNode(previous.project?.id ?? previous.node.id);
    });
    return true;
  }
  // D4: refresh the map when the library changes, keeping what the reader has open.
  const readingSummaryEvidence = panel === "details" && shownSummaryEvidence?.status === "opened";
  const latest = useRef({ snapshot, openedDocument, selection, readingSummaryEvidence });
  useEffect(() => { latest.current = { snapshot, openedDocument, selection, readingSummaryEvidence }; });
  useEffect(() => {
    if (!member || !connected) return;
    async function refreshMap() {
      const { snapshot: base, openedDocument: opened } = latest.current;
      // Never swap the map under a running answer or an open citation; the next check retries.
      const quiet = () => !runBusy.current && !citationOpen.current && !latest.current.readingSummaryEvidence
        && document.visibilityState === "visible";
      if (!base || refreshAbort.current || pendingDocument.current || opened?.evidenceId || !quiet()) return;
      const started = navigation.current;
      const abort = new AbortController();
      refreshAbort.current = abort;
      try {
        const next = await loadGraph(abort.signal, fetch, true);
        if (next.generation === base.generation && (!opened || opened.snapshot.generation === next.generation)) {
          // Checked and current: an earlier "may be stale" warning no longer holds.
          setMapStale(false);
          return;
        }
        let view: Awaited<ReturnType<typeof loadMemberView>> | undefined;
        let project = opened?.project;
        if (opened) {
          const documentId = notionPageId(opened.node.id);
          if (documentId) {
            view = await loadMemberView(abort.signal, { document_id: documentId });
            // The document may have moved to another project; page with the project it is in now.
            const edge = view.snapshot.edges.find(item => item.type === "contains" && item.target === opened.node.id);
            project = edge ? { id: "docs:" + edge.source, next: view.next, newer: true } : undefined;
          }
          else if (project) {
            const request = { expand: project.id, document_cursor: project.cursor };
            view = await loadMemberView(abort.signal, request).catch(async cause => {
              // The page's first document may have left the list (the server answers 503); only then
              // fall back to the newest page. Denials and timeouts keep the current view.
              if (!project?.cursor || !(cause instanceof HttpError && cause.status === 503)) throw cause;
              const first = await loadMemberView(abort.signal, { expand: project.id });
              project = { ...project, cursor: undefined, newer: false };
              return first;
            });
          } else view = await loadMemberView(abort.signal, { expand: opened.node.id });
          // Another change landed between the two reads; the next check takes both together.
          if (view.snapshot.generation !== next.generation) return;
        }
        if (abort.signal.aborted || navigation.current !== started || pendingDocument.current
            || latest.current.openedDocument !== opened || !quiet()) return;
        graph.current?.keepViewport();
        setSnapshot(next);
        const shown = view?.snapshot ?? next;
        setOpenedDocument(view && opened ? { ...opened, snapshot: view.snapshot, restored: true,
          project: project && { ...project, next: view.next } } : undefined);
        const kept = latest.current.selection;
        if (kept && !(kept.kind === "node" ? shown.nodes : shown.edges).some(item => item.id === kept.id)) setSelection(null);
        setMapStale(false);
        setDocumentFeedback(REFRESH_APPLIED);
      } catch (cause) {
        if (cause instanceof HttpError && (cause.status === 401 || cause.status === 403)) hideUnauthorizedGraph();
        // Other failures leave the current map; the next interval tries again. Say so when the server is
        // gone; the warning stays until a check gets through.
        else if (serverUnreachable(cause) && !abort.signal.aborted) {
          setMapStale(true);
          setDocumentFeedback(current => current === REFRESH_APPLIED ? "" : current);
        }
      } finally {
        if (refreshAbort.current === abort) refreshAbort.current = undefined;
      }
    }
    const timer = setInterval(() => void refreshMap(), MAP_REFRESH_MS);
    const onVisible = () => { if (document.visibilityState === "visible") void refreshMap(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); refreshAbort.current?.abort(); };
  }, [member, connected, hideUnauthorizedGraph]);
  const openedProject = openedDocument?.project;
  const projectPaging = openedProject && {
    older: openedProject.next !== undefined, newer: openedProject.newer,
    onOlder() { if (openedProject.next) void openNode(openedProject.id, openedProject.next); },
    onNewest() { void openNode(openedProject.id); },
  };
  function showCitation(citation: Citation, answer: Answer) {
    navigation.current++;
    const targets = citationTargets(mapSnapshot, answer, citation);
    citationOpen.current = targets.length > 0;
    if (targets.length) graph.current?.showCitation(targets, citation.evidence_id);
    else if (member) void openDocument(citation.source_id, citation);
  }
  const leaveThread = useCallback(() => {
    citationOpen.current = false;
    graph.current?.returnFromCitation();
    graph.current?.clearCitation();
  }, []);
  return <SampleRecords.Provider value={sampleRecords}><div className="workspace" data-appearance={appearance}>
    <a className="skip-link" href={privateThreads ? "#private-conversations" : "#question"}>{privateThreads ? "개인 대화로 건너뛰기" : "질문 입력으로 건너뛰기"}</a>
    <header className="header">
      <div className="brand"><Image src="/design/aolda-logo.svg" alt="" width={32} height={32} unoptimized /><span className="wordmark">aolda</span><span className="brand-divider">/</span><h1>AIMS</h1><a className="nav-map" href="#graph">지식 지도</a></div>
      <div className="header-actions"><span className="demo-label">{connected && (member ? (sampleRecords ? "시연용 가짜 기록" : "Notion 문서 기준") : "합성 자료 · 로컬 미리보기")}</span>
        {connected && (privateThreads || server === "private-drafts") && (
          // Use document navigation in both directions so Back and Forward also run the draft's beforeunload guard.
          <a className="nav-map" href={privateThreads ? "/" : "/conversations/"}>{privateThreads ? "합성 답변 예시" : "개인 대화"}</a>
        )}
        <button className="secondary" type="button" disabled={!snapshot} onClick={reload} title="현재 답변과 탐색을 비우고 자료를 다시 불러옵니다">자료 새로고침</button><button className="secondary theme-toggle" type="button" aria-pressed={appearance === "light"} onClick={() => setAppearance(current => current === "dark" ? "light" : "dark")}>밝은 화면</button></div>
    </header>
    <main className="knowledge-layout">
      {mapSnapshot ? <GraphPanel ref={graph} snapshot={mapSnapshot} appearance={appearance} selection={selection} onSelect={select}
        onShowDetails={() => setDetailFocus({})} projectFocusRequest={projectFocusRequest}
        documentFeedback={[documentFeedback, mapStale ? REFRESH_UNREACHABLE : ""].filter(Boolean).join(" ")} onOpenDocument={member ? id => void openDocument(id) : undefined}
        onOpenNode={member ? (id, focusProject) => void openNode(id, undefined, focusProject) : undefined} projectPaging={projectPaging} focusId={openedDocument?.node.id} generation={mapSnapshot.generation}
        onAccessDenied={hideUnauthorizedGraph} onSearchChange={() => { cancelDocument(); navigation.current++; userMoves.current++; }}
        onUserMove={() => { navigation.current++; userMoves.current++; }}
        onSaveExploration={() => { savedDocument.current = openedDocument; }}
        onRestoreExploration={() => {
          cancelDocument();
          const previous = savedDocument.current;
          if (!reopenIfStale(previous)) setOpenedDocument(previous && { ...previous, evidenceId: undefined, beforeCitation: undefined, restored: true });
        }}
        onCitationReturn={() => {
          cancelDocument();
          citationOpen.current = false;
          if (openedDocument?.evidenceId) {
            const previous = openedDocument.beforeCitation;
            if (!reopenIfStale(previous)) setOpenedDocument(previous && { ...previous, restored: true });
          }
        }} onOverview={() => {
          if (!closeDocument()) return false;
          citationOpen.current = false;
          graph.current?.clearCitation();
          select(null);
          return true;
        }} /> :
        <section className="graph-panel graph-unavailable" aria-label="공유 그래프 자료"><h2>{member ? "지식 지도" : "지식 그래프"}</h2><p role={graphError || server === "unavailable" ? "alert" : undefined}>{server === "unavailable" ? "자료 서버에 연결하지 못했습니다." : graphError || "지식 지도를 불러오고 있습니다."}</p>{(graphError || server === "unavailable") && <button className="secondary" type="button" onClick={server === "unavailable" ? onReconnect : reload}>자료 다시 불러오기</button>}</section>}
      {!connected ? <section className="agent-column" aria-label="질문" aria-busy={!server} /> : privateThreads ? <ConversationPanel snapshot={snapshot} onCitation={showCitation} onLeaveThread={leaveThread}
        mode={answerMode} onCheckMode={onCheckMode} /> :
        <AgentPanel key={`${attempt}:${conversationAttempt}`} snapshot={visibleSnapshot} mapSnapshot={mapSnapshot} mapEvidenceId={openedDocument?.evidenceId}
          member={member} retrievalMode={retrievalMode} threadId={retrievalMode ? threadId : undefined} onReport={member ? reportNode : undefined}
        conversationError={conversationError} graphPending={checkingGraph || (!snapshot && !graphError)} onNewConversation={newConversation}
        context={mapSnapshot && selection && selected ? { ...selection, dataset_id: mapSnapshot.dataset_id, generation: mapSnapshot.generation } : undefined}
        contextFollowed={followedSelection}
        contextLabel={selected?.label} panel={panel} onPanel={next => { setDetailFocus(undefined); setPanel(next); }} onClearContext={() => select(null)}
        summaryEvidence={shownSummaryEvidence} onOpenSummarySource={edgeId => void openSummarySource(edgeId)} detailFocus={detailFocus}
        onReloadSummaryProject={() => {
          const project = mapSnapshot && openMemberProject(mapSnapshot);
          if (project) void openNode(project.id, undefined, true);
        }}
        onReturnToSummary={() => {
          setSummaryEvidence(undefined);
          setDetailFocus({ sourceId: shownSummaryEvidence?.edgeId });
        }}
        onQuestion={() => { cancelDocument(); allowQuestionFocus.current = !retrievalMode && !selection; focusedAnswer.current = "";
          keepAnswerPanel.current = ""; questionNavigation.current = navigation.current; questionMoves.current = userMoves.current; }}
        onAnswered={member ? followAnswer : undefined}
        onOpenDocument={member ? id => void openDocument(id) : undefined}
        onView={view => {
          if (epoch.current !== attempt) return;
          runBusy.current = busy(view);
          if (view.conversationUnavailable) checkGraphAccess(visibleSnapshot);
          if (!view.answer) { focusedAnswer.current = ""; citationOpen.current = false; graph.current?.clearCitation(); }
          if (view.status === "completed" && view.answer && allowQuestionFocus.current && focusedAnswer.current !== view.answer.answer_id) {
            focusedAnswer.current = view.answer.answer_id;
            const targets = view.answer.citations.flatMap(citation => citationTargets(snapshot, view.answer, citation));
            if (targets.length) graph.current?.focusQuestion(targets);
          }
          if (view.graphUnavailable) hideGraph(member ? "지도를 다시 확인해야 해서 닫았습니다. 자료를 다시 불러와 주세요." : "자료의 권한 또는 버전을 확인할 수 없어 그래프를 닫았습니다. 자료를 다시 불러와 주세요.");
        }}
        onCitation={showCitation} />}
    </main>
    <p className="scope-note">{!connected ? "" : privateThreads ? "개인 대화와 초안은 서버에 저장됩니다."
      : member ? "질문은 내가 볼 수 있는 Notion 문서 전체에서 근거를 찾아 답하고, 답이 나오면 지도가 첫 근거 문서로 이동합니다. '그건 왜?' 같은 짧은 후속 질문은 직전 답변의 문서 안에서 찾습니다. 지도에서 활동 공간·프로젝트·문서를 고르면 그 안에서 먼저 찾습니다."
      : retrievalMode ? "같은 대화의 이전 탐색 경로를 이어갑니다. 지도 선택은 질문 범위를 변경하지 않습니다."
      : "그래프·답변·인용은 서버의 같은 합성 자료를 사용합니다. 예시 질문과 선택 항목의 근거 질문을 지원하며, 실제 운영 자료는 포함하지 않습니다."}</p>
  </div></SampleRecords.Provider>;
}
