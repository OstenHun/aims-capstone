"use client";

import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { facets, isMemberLibrary, memberFacetMode, memberInitialView, memberLibrary, memberPath, openMemberBoard, openMemberProject, presentationGraph, visibleNodeIds } from "../graph/presentation";
import { EXPLORER_NODE_COLORS, KIND_LABELS, NODE_COLORS } from "../graph/colors";
import { searchGraph, visibleSelection } from "../graph/exploration";
import type { Appearance, Exploration, MapStage, NodeKind, Selection, Viewport } from "../graph/types";
import { GraphCanvas, type GraphControls } from "./GraphCanvas";
import { ProjectSearch } from "./ProjectSearch";
import Image from "next/image";
import type { GraphFixture, GraphNodeData } from "../graph/types";
import { searchMemberGraph } from "../lib/graph";
import { HttpError } from "../lib/transport";

export type GraphPanelControls = { keepViewport(): void; prepareCitation(): void; showCitation(targets: Selection[], evidenceId: string): void; clearCitation(): void;
  focusQuestion(targets: Selection[]): void; focusDocument(selection: Selection): void; returnFromCitation(): boolean };
type SearchPageRequest = { term: string; cursor: string };
type SearchResults = { term: string; request?: SearchPageRequest; documents: GraphNodeData[]; next?: string; failed?: boolean; generation?: string };
/** Paging of an opened project's documents, newest first. */
export type ProjectPaging = { older: boolean; newer: boolean; onOlder(): void; onNewest(): void };
type Props = { appearance: Appearance; snapshot: GraphFixture; selection: Selection | null; onSelect(selection: Selection | null): void;
  onShowDetails?(): void;
  projectFocusRequest?: number;
  navigation?: { rootId: string; nodeIds: string[]; label: string }; citationPinned?: boolean; onCitationReturn?(): void;
  onOpenDocument?(id: string): void; onOverview?(): boolean; onAccessDenied?(): void; onSearchChange?(): void;
  onSaveExploration?(): void; onRestoreExploration?(): void; documentFeedback?: string;
  onOpenNode?(id: string, focusProject?: boolean): void; projectPaging?: ProjectPaging; focusId?: string; generation?: string;
  onUserMove?(): void };
export const GraphPanel = forwardRef<GraphPanelControls, Props>(function GraphPanel({ appearance, snapshot, selection, onSelect,
  navigation, citationPinned, onCitationReturn, onOpenDocument, onOverview, onAccessDenied, onSearchChange,
  onSaveExploration, onRestoreExploration, documentFeedback, onOpenNode, projectPaging, focusId, generation, onUserMove, onShowDetails,
  projectFocusRequest }, ref) {
  const nodes = new Map(snapshot.nodes.map(node => [node.id, node]));
  const member = isMemberLibrary(snapshot);
  const documentCount = snapshot.nodes.filter(node => node.kind === "document").length;
  const openProject = openMemberProject(snapshot);
  const openBoard = openMemberBoard(snapshot);
  const facetMode = memberFacetMode(snapshot);
  const projectFacets = openProject && facetMode?.mode === "facets" ? snapshot.nodes.filter(node => node.kind === "facet") : [];
  const overviewId = projectFacets.length ? openProject?.id : undefined;
  const projectId = openProject?.id;
  const overviewRef = useRef<HTMLElement>(null);
  const foldProjectRef = useRef<HTMLButtonElement>(null);
  const lastProjectFocus = useRef(projectFocusRequest);
  const resultsRef = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const requestedFocus = projectFocusRequest !== lastProjectFocus.current;
    lastProjectFocus.current = projectFocusRequest;
    if (!projectId || (!overviewId && !requestedFocus)) return;
    // The newly opened project introduces its own controls and takes over keyboard focus.
    if (resultsRef.current) resultsRef.current.open = false;
    if (document.activeElement?.matches("input, textarea")) return;
    const overview = overviewRef.current;
    const heading = overview?.querySelector("h3") ?? foldProjectRef.current;
    heading?.focus({ preventScroll: true });
    (overview ?? heading)?.scrollIntoView({ block: "nearest" });
  }, [projectId, overviewId, projectFocusRequest]);
  const openBoardOfProject = openProject && snapshot.edges.find(edge => edge.type === "includes" && edge.target === openProject.id)?.source;
  const legend = member ? Array.from(new Set(snapshot.nodes.map(node => node.kind))) : Object.keys(KIND_LABELS) as NodeKind[];
  const relationTypes = useMemo(() => Array.from(new Set(snapshot.edges.map(edge => edge.type))).sort(), [snapshot]);
  const [citation, setCitation] = useState<{ targets: Selection[]; evidenceId: string } | null>(null);
  const [beforeCitation, setBeforeCitation] = useState<Exploration | null>(null);
  const graph = useRef<GraphControls>(null);
  const [ready, setReady] = useState(false);
  const [chosenRelations, setRelations] = useState(relationTypes);
  // Member views swap whole snapshots with different relation types; they always show every relation.
  const relations = member ? relationTypes : chosenRelations;
  const [query, setQuery] = useState("");
  const [resultsOpen, setResultsOpen] = useState(false);
  const [remote, setRemote] = useState<SearchResults>();
  const [searchPage, setSearchPage] = useState<SearchPageRequest>();
  const remoteGeneration = useRef<string | undefined>(undefined);
  // A refreshed library makes earlier title-search results stale; search the current term again.
  useEffect(() => { setRemote(undefined); setSearchPage(undefined); }, [generation]);
  const [viewport, setViewport] = useState<Viewport | null>(null);
  const [saved, setSaved] = useState<Exploration | null>(null);
  const [message, setMessage] = useState("");
  const [questionTargets, setQuestionTargets] = useState<Selection[]>([]);
  const [preview, setPreview] = useState<GraphNodeData | null>(null);
  const [mapView, setMapView] = useState<"overview" | "focus">("overview");
  const [stage, setStage] = useState<MapStage>("overview");
  const [revealed, setRevealed] = useState<string[]>([]);
  // Read the hovered node from the current map, so a refresh never leaves an old summary on screen.
  const hoveredId = preview?.id;
  const fixture = useMemo(() => presentationGraph(snapshot, navigation?.rootId, navigation ? `${navigation.label} 펼치기` : undefined), [snapshot, navigation]);
  const hovered = hoveredId ? fixture.nodes.find(node => node.id === hoveredId) : undefined;
  const visibleIds = useMemo(() => visibleNodeIds(fixture, stage, revealed, navigation?.nodeIds), [fixture, stage, revealed, navigation?.nodeIds]);
  const pendingViewport = useRef<Viewport | null>(null);
  const pendingFit = useRef(false);
  const searchTarget = useRef<Selection | null>(null);
  useEffect(() => {
    if (pendingViewport.current) { graph.current?.restore(pendingViewport.current); pendingViewport.current = null; }
    if (pendingFit.current) { graph.current?.fit(); pendingFit.current = false; }
    if (searchTarget.current) { graph.current?.focus(searchTarget.current); searchTarget.current = null; }
  }, [visibleIds]);
  function restoreViewport(view: Viewport) {
    // Restore in this click, then reapply after child visibility and stage effects have run.
    pendingFit.current = false;
    pendingViewport.current = view;
    graph.current?.restore(view);
  }
  function targetNodeIds(targets: Selection[]) {
    return targets.flatMap(target => target.kind === "node" ? [target.id] : snapshot.edges.filter(edge => edge.id === target.id).flatMap(edge => [edge.source, edge.target]));
  }
  function reveal(targets: Selection[]) {
    const ids = targetNodeIds(targets);
    setRevealed(current => Array.from(new Set([...current, ...ids])));
  }
  function choose(next: Selection | null, fromSearch = false) {
    if (next?.kind === "node" && fromSearch && !nodes.has(next.id)) {
      onOpenDocument?.(next.id);
      return;
    }
    const chosen = next?.kind === "node" ? nodes.get(next.id) : undefined;
    const opened = openProject ?? openBoard;
    // The folded document list unfolds below the facets.
    if (member && onOpenNode && chosen?.id.startsWith("docs:")) {
      setPreview(null); setResultsOpen(false);
      onOpenNode(chosen.id);
      return;
    }
    if (member && onOpenNode && chosen && (chosen.kind === "project" || chosen.id.startsWith("board:")) && chosen.id !== opened?.id) {
      setPreview(null); setResultsOpen(false);
      onOpenNode(chosen.id);
      return;
    }
    // Choosing the open workspace or project again folds it one level; Aolda folds everything.
    if (member && opened && chosen && selection?.id === chosen.id && (chosen.id === opened.id || chosen.id === memberLibrary)) {
      fold(chosen.id === memberLibrary);
      return;
    }
    if (member && fromSearch) searchTarget.current = next;
    setPreview(null); setResultsOpen(false);
    if (next?.id.startsWith("view:facet:")) { setStage(next.id.slice("view:facet:".length) as MapStage); setMessage(next.id.endsWith(":technology") ? `기술과 선택 이유의 ${navigation?.label ?? "합성 근거"}를 펼쳤습니다.` : "이 항목은 이번 구현 범위에서 아직 연결하지 않았습니다."); return; }
    if (next?.id.startsWith("view:")) { setMessage("조직 탐색 안내입니다. 실제 조직 자료와 질문 맥락은 연결하지 않았습니다."); return; }
    if (!member && next?.id === "project-ams") setStage("project");
    if (next) reveal([next]);
    onSelect(next);
  }
  const results = searchGraph(snapshot, query, relations);
  const term = query.trim();
  const searchRemote = Boolean(member && onOpenDocument && term && resultsOpen);
  const request = searchPage?.term === term ? searchPage : undefined;
  useEffect(() => {
    if (!searchRemote) return;
    const abort = new AbortController();
    const timer = setTimeout(() => {
      searchMemberGraph(abort.signal, term, request?.cursor).then(({ snapshot: result, next }) => {
        if (abort.signal.aborted) return;
        // The library changed between result pages: start the search over instead of mixing lists.
        if (request && remoteGeneration.current !== result.generation) { setSearchPage(undefined); return; }
        remoteGeneration.current = result.generation;
        setRemote(previous => ({ term, request, next, generation: result.generation, documents: [
          ...(request && previous?.term === term ? previous.documents : []),
          ...result.nodes.filter(node => node.kind === "document"),
        ] }));
      }).catch(cause => {
        if (abort.signal.aborted) return;
        if (cause instanceof HttpError && (cause.status === 401 || cause.status === 403)) {
          onAccessDenied?.();
        } else {
          setRemote(previous => ({ term, request, failed: true,
            documents: request && previous?.term === term ? previous.documents : [], next: request?.cursor }));
        }
      });
    }, request ? 0 : 250);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [onAccessDenied, request, searchRemote, term, generation]);
  const remoteResult = searchRemote && remote?.term === term ? remote : undefined;
  const resultNodes = [...new Map([...results.nodes, ...(remoteResult?.documents ?? [])].map(node => [node.id, node])).values()];
  const searching = searchRemote && (!remoteResult || remoteResult.request !== request);
  // Members search documents and projects; relation rows are not shown or counted for them.
  const shownEdges = member ? [] : results.edges;
  const selected = selection?.kind === "node" ? nodes.get(selection.id) : snapshot.edges.find(edge => edge.id === selection?.id);
  const colors = appearance === "light" ? EXPLORER_NODE_COLORS : NODE_COLORS;

  function filter(next: string[]) {
    setRelations(next);
    const visible = visibleSelection(snapshot, selection, next);
    if (visible?.id !== selection?.id || visible?.kind !== selection?.kind) onSelect(visible);
    setCitation(null);
  }
  function save() {
    const current = graph.current?.getViewport();
    if (!current) return;
    setSaved({ selection, relations: [...relations], query, viewport: current, stage, revealed: [...revealed] });
    onSaveExploration?.();
    setMessage(member ? "지금 보는 위치와 선택을 저장했습니다." : "현재 선택·필터·화면 위치를 저장했습니다.");
  }
  function restore() {
    if (!saved) return;
    onRestoreExploration?.();
    onSelect(saved.selection); setRelations([...saved.relations]); setQuery(saved.query); setCitation(null);
    // A pinned detail can preview a saved exploration without losing its original return point.
    if (!citationPinned) setBeforeCitation(null);
    setStage(saved.stage ?? "overview"); setRevealed([...(saved.revealed ?? [])]); setMapView("overview");
    restoreViewport(saved.viewport);
    setMessage("저장한 탐색으로 돌아왔습니다.");
  }

  function prepareCitation() {
    const current = graph.current?.getViewport();
    if (!beforeCitation && current) {
      setBeforeCitation({ selection, relations: [...relations], query, viewport: current, stage, revealed: [...revealed], mapView });
    }
  }

  useImperativeHandle(ref, () => ({
    focusDocument(target) { choose(target, true); },
    // Called before the snapshot is replaced by a newer one; restored after the new map renders.
    keepViewport() { const current = graph.current?.getViewport(); if (current) restoreViewport(current); },
    prepareCitation,
    showCitation(targets, evidenceId) {
      setPreview(null);
      prepareCitation();
      reveal(targets); if (!member) setStage("technology");
      const edgeIds = new Set(targets.filter(target => target.kind === "edge").map(target => target.id));
      const needed = snapshot.edges.filter(edge => edgeIds.has(edge.id)).map(edge => edge.type);
      setRelations(Array.from(new Set([...relations, ...needed])));
      const preferred = targets.find(target => target.kind === selection?.kind && target.id === selection.id)
        ?? targets.find(target => target.kind === "node" && nodes.get(target.id)?.kind === (member ? "document" : "technology")) ?? targets[0];
      setQuery(""); onSelect(preferred); setCitation({ targets, evidenceId });
      setMessage(member ? "답변의 근거 문서를 강조했습니다." : "인용에 연결된 노드·관계를 강조했습니다. 필요한 관계 필터를 열었습니다.");
    },
    clearCitation() { setCitation(null); setBeforeCitation(null); setQuestionTargets([]); },
    returnFromCitation,
    focusQuestion(targets) {
      const edgeIds = new Set(targets.filter(target => target.kind === "edge").map(target => target.id));
      const needed = snapshot.edges.filter(edge => edgeIds.has(edge.id)).map(edge => edge.type);
      setRelations(current => Array.from(new Set([...current, ...needed])));
      setQuestionTargets(targets); setMapView("focus");
      reveal(targets); if (!member) setStage("technology");
      setMessage("답변의 근거가 있는 영역입니다. 전체 지도로 돌아가도 답변과 선택은 유지됩니다.");
    },
  }));
  function returnFromCitation() {
    if (!beforeCitation) return false;
    onSelect(beforeCitation.selection); setRelations(beforeCitation.relations); setQuery(beforeCitation.query);
    setStage(beforeCitation.stage ?? "overview"); setRevealed([...(beforeCitation.revealed ?? [])]); setMapView(beforeCitation.mapView ?? "overview");
    restoreViewport(beforeCitation.viewport);
    setCitation(null); setBeforeCitation(null);
    setMessage("인용을 보기 전의 탐색으로 돌아왔습니다.");
    onCitationReturn?.();
    return true;
  }
  function fold(all = false) {
    if (!all && openBoardOfProject && onOpenNode) onOpenNode(openBoardOfProject);
    else overview();
  }
  function overview() {
    onUserMove?.();
    if (onOverview?.()) return;
    setQuestionTargets([]); setStage("overview"); setRevealed(targetNodeIds(selection ? [selection] : [])); setMapView("overview");
    // Fit after GraphCanvas applies the updated visible nodes, including edge endpoints.
    pendingViewport.current = null;
    pendingFit.current = true;
    setMessage(selected ? `방금 살펴본 기록 · ${selected.label}. 선택과 질문은 유지됩니다.` : "전체 지도로 돌아왔습니다. 답변과 작성 중 질문은 유지됩니다.");
  }

  return <section id="graph" className="graph-panel" aria-labelledby="graph-heading">
    <div className="panel-title map-toolbar"><h2 id="graph-heading">{mapView === "overview" ? "Aolda 지식 지도" : member ? "질문 관련 문서" : "AMS · 질문 관련 기록"}</h2>{!projectFacets.length && <span className="live-label">{member ? (openProject ?? openBoard)?.label ?? "조직 지도" : navigation?.label ?? "합성 자료"}</span>}<button className="secondary" type="button" disabled={!ready} onClick={overview}>← 전체 지도</button></div>
    {member && !openProject && onOpenNode && <ProjectSearch generation={generation} onChange={onSearchChange} onAccessDenied={onAccessDenied}
      onOpen={id => { setPreview(null); setResultsOpen(false); onOpenNode(id, true); }} />}
    <div className="graph-search"><label className="sr-only" htmlFor="graph-search">{member ? "문서 제목 검색" : "그래프에서 찾기"}</label><input id="graph-search" type="search" value={query} maxLength={member ? 100 : undefined} onFocus={() => setResultsOpen(true)} onChange={event => { onSearchChange?.(); setSearchPage(undefined); setQuery(event.target.value); setResultsOpen(true); }} placeholder={member ? "문서 제목 검색 — 본문 내용은 오른쪽에 질문하세요" : "노드·관계 찾기 — 예: Thanos"} />{!member && <span>{snapshot.nodes.length}개 노드 · {snapshot.edges.filter(edge => relations.includes(edge.type)).length}개 관계</span>}</div>
    <details ref={resultsRef} className="graph-results" open={query.trim() ? resultsOpen : undefined} onToggle={event => setResultsOpen(event.currentTarget.open)}>
      <summary>목록에서 찾기{term ? ` · ${resultNodes.length + shownEdges.length}개 결과` : ""}</summary>
      <div className="result-list">
        {searching && <p className="muted" role="status">{member ? "모든 문서에서 찾고 있습니다." : "발행 문서를 검색하고 있습니다."}</p>}
        {remoteResult?.failed && !searching && <p className="muted" role="status">{member ? "문서를 찾지 못했습니다. 잠시 뒤 다시 입력해 주세요." : "전체 문서 검색을 확인하지 못했습니다."}</p>}
        {!resultNodes.length && !shownEdges.length && !searching && !remoteResult?.failed && <p className="muted">{member ? "제목에 이 말이 들어간 문서가 없습니다. 다른 낱말로 찾거나 오른쪽에서 질문해 보세요." : "일치하는 항목이 없습니다. 다른 검색어를 입력하세요."}</p>}
        {resultNodes.map(node => <button key={node.id} className="result-item" type="button" aria-pressed={selection?.id === node.id} onClick={() => choose({ kind: "node", id: node.id }, true)}><span className="node-dot" style={{ background: colors[node.kind] }} /><span>{node.label}<small>{KIND_LABELS[node.kind]} · {node.summary}</small></span></button>)}
        {shownEdges.map(edge => <button key={edge.id} className="result-item" type="button" aria-pressed={selection?.id === edge.id} onClick={() => choose({ kind: "edge", id: edge.id }, true)}><span className="edge-mark" aria-hidden="true">↗</span><span>{edge.label}<small>{nodes.get(edge.source)?.label} → {nodes.get(edge.target)?.label}</small></span></button>)}
        {remoteResult?.next && <button className="secondary" type="button" disabled={searching}
          onClick={() => setSearchPage({ term, cursor: remoteResult.next! })}>{member ? "찾은 문서 더 보기" : "검색 결과 더 보기"}</button>}
      </div>
    </details>
    {openProject && projectFacets.length > 0 && <section ref={overviewRef} className="project-overview" aria-labelledby="project-overview-title">
      <h3 id="project-overview-title" tabIndex={-1}>{openProject.label}</h3>
      <div className="facet-list project-facets" role="group" aria-label="프로젝트 공통 항목">
        {projectFacets.map(node => <button type="button" className="secondary" key={node.id}
          aria-pressed={selection?.id === node.id} onClick={() => {
            choose({ kind: "node", id: node.id });
            onShowDetails?.();
          }}>
          {node.label}<small>{facetStatus(node.summary)}</small>
        </button>)}
      </div>
    </section>}
    {member ? <div className="facet-navigation" role="group" aria-label="프로젝트 문서 탐색">
      {openProject ? <>
        <button ref={foldProjectRef} type="button" className="secondary" aria-expanded="true" onClick={() => fold()}>{projectFacets.length ? "프로젝트 접기" : `${openProject.label} 접기`}</button>
        {facetMode?.folded && onOpenNode && <button type="button" className="secondary" aria-expanded="false" onClick={() => onOpenNode(facetMode.folded!.id)}>{facetMode.folded.label} 펼치기</button>}
        {facetMode?.mode === "documents" && onOpenNode && <button type="button" className="secondary" aria-expanded="true" onClick={() => onOpenNode(openProject.id)}>문서 목록 접기</button>}
        {projectPaging?.newer && <button type="button" className="secondary" onClick={projectPaging.onNewest}>최신 문서로</button>}
        {projectPaging?.older && <button type="button" className="secondary" onClick={projectPaging.onOlder}>이전 문서 더 보기</button>}
      </> : openBoard ? <button type="button" className="secondary" aria-expanded="true" onClick={() => fold()}>{openBoard.label} 접기</button>
        : <p className="muted">활동 공간을 누르면 프로젝트가, 프로젝트를 누르면 공통 항목이나 문서가 펼쳐집니다.</p>}
    </div> : null}
    {/* Map loading and failure notices sit right above the map, where the click happened. */}
    {member && <p className="graph-feedback map-feedback" aria-live="polite">{documentFeedback}</p>}
    {!member && <div className="facet-navigation" aria-label="AMS 탐색">
      <button type="button" className="secondary" aria-expanded={stage !== "overview"} onClick={() => setStage(stage === "overview" ? "project" : "overview")}>{stage === "overview" ? "AMS 펼치기" : "AMS 접기"}</button>
      {stage !== "overview" && <div className="facet-list">{facets.map(([id, label]) => <button type="button" className="secondary" key={id} aria-pressed={stage === id} onClick={() => choose({ kind: "node", id: `view:facet:${id}` })}>{label}<small>{id === "technology" ? navigation?.label ?? "합성 근거" : "미연결"}</small></button>)}</div>}
    </div>}
    <div className="graph-stage" data-ready={ready} data-map-view={mapView} data-map-stage={stage}>
      <GraphCanvas ref={graph} accessibleName={member ? "Aolda 조직 지도" : "AMS 예시 지식 그래프"} fixture={fixture} initialIds={member ? memberInitialView(snapshot, focusId) : undefined} stage={stage} visibleIds={visibleIds} citation={citation} questionTargets={questionTargets} appearance={appearance} selection={selection} relations={relations} onSelect={choose} onPreview={setPreview} onViewport={setViewport} onReady={setReady} onUserMove={onUserMove} />
      <p className="map-breadcrumb">{member ? `${memberPath(snapshot, (openProject ?? openBoard)?.id ?? memberLibrary).join(" / ")}${facetMode?.mode === "facets" ? ` · 공통 항목 6개 · 근거 문서 ${documentCount}건` : openProject ? ` · 문서 ${documentCount}건 표시` : ""}` : <>Aolda / {stage === "overview" ? "전체 지도" : `AMS / ${facets.find(([id]) => id === stage)?.[1] ?? "공통 항목"}`} · 조직은 화면용 안내</>}</p>
      {hovered && <div className="node-preview" role="tooltip"><p className="eyebrow">{KIND_LABELS[hovered.kind]}</p><h3>{hovered.label}</h3><p>{hovered.summary}</p><small>{member && (hovered.kind === "project" || hovered.id.startsWith("board:")) ? (hovered.id === (openProject ?? openBoard)?.id ? "다시 누르면 접힙니다." : "누르면 안의 목록이 펼쳐집니다.")
        : hovered.id.startsWith("docs:") ? "누르면 문서 목록이 펼쳐집니다." : hovered.kind === "facet" || hovered.kind === "point" ? "누르면 근거 문서로 가는 선이 강조됩니다. [n]은 선의 근거 번호입니다." : "클릭하면 이 기록을 선택합니다."}</small></div>}
      <div className="graph-navigation" role="group" aria-label="그래프 화면 조절">
        <button className="secondary" type="button" disabled={!ready} onClick={() => { onUserMove?.(); graph.current?.zoomBy(1 / 1.2); }} aria-label="그래프 축소">−</button>
        <span className="graph-scale">{viewport ? `${Math.round(viewport.zoom * 100)}%` : "준비 중"}</span>
        <button className="secondary" type="button" disabled={!ready} onClick={() => { onUserMove?.(); graph.current?.zoomBy(1.2); }} aria-label="그래프 확대">+</button>
        <button className="secondary" type="button" disabled={!ready} onClick={overview} aria-label="그래프 전체 보기"><Image src="/design/fit.svg" alt="" width={20} height={20} unoptimized /></button>
      </div>
    </div>
    {!member && stage !== "overview" && stage !== "project" && stage !== "technology" && <p className="scope-notice" role="status">{facets.find(([id]) => id === stage)?.[1]} · 이번 구현 범위에서 아직 연결하지 않았습니다.</p>}
    {beforeCitation && <div className="citation-focus" data-citation={citation?.evidenceId ?? ""}>
      <span>{member ? "답변 근거 문서를 보는 중" : citation ? `인용 경로 · ${citation.targets.filter(target => target.kind === "node").length}개 노드 · ${citation.targets.filter(target => target.kind === "edge").length}개 관계` : "인용 경로 탐색 중"}</span>
      <button className="text-button" type="button" onClick={returnFromCitation}>{member ? "근거 보기 전 지도로 돌아가기" : "인용 전 탐색으로 돌아가기"}</button>
    </div>}
    <p id="graph-help" className="graph-help">끌어서 이동 · 휠로 확대 · 키보드는 목록에서 선택, 지도에서 방향키로 이동</p>
    <div className="graph-selection" data-selection={selection?.id ?? ""}>
      {selected ? <><div><p className="eyebrow">{member ? "선택한 항목" : `선택한 ${selection?.kind === "node" ? "노드" : "관계"}`}</p><h3>{"source" in selected ? `${nodes.get(selected.source)?.label} → ${selected.label} → ${nodes.get(selected.target)?.label}` : selected.label}</h3></div><div className="selection-actions"><button className="secondary" type="button" disabled={!ready} onClick={() => { if (selection) graph.current?.focus(selection); }}>선택 확대</button></div></> : <p className="muted">{member ? "항목에 마우스를 올리면 요약이 보이고, 누르면 선택됩니다." : "노드에 마우스를 올려 미리보고, 클릭해서 기록을 선택하세요."}</p>}
    </div>
    <ul className="graph-legend" aria-label="노드 색상 안내">{legend.map(kind => <li key={kind}><span className="node-dot" style={{ background: colors[kind] }} />{member && kind === "topic" ? "조직·활동 공간" : KIND_LABELS[kind]}</li>)}</ul>
    <div className="graph-tools"><button className="secondary" type="button" disabled={!ready} onClick={save}>{member ? "지금 위치 저장" : "탐색 저장"}</button><button className="secondary" type="button" disabled={!saved || !ready} onClick={restore}>{member ? "저장한 위치로" : "이전 탐색"}</button>{!member && <span className="viewport-readout" aria-label="현재 그래프 위치">{viewport ? `${viewport.zoom.toFixed(3)} · ${viewport.x.toFixed(2)} · ${viewport.y.toFixed(2)}` : "준비 중"}</span>}</div>
    <p className="graph-feedback" aria-live="polite">{member ? message : documentFeedback || message}</p>
    {!member && <details className="graph-filters"><summary>관계 필터 · {relations.length}/{relationTypes.length}개 선택</summary><div className="filter-actions"><button className="text-button" type="button" onClick={() => filter(relationTypes)}>모두 선택</button><button className="text-button" type="button" onClick={() => filter([])}>모두 해제</button></div><div className="relation-grid">{relationTypes.map(type => <label key={type}><input type="checkbox" checked={relations.includes(type)} onChange={() => filter(relations.includes(type) ? relations.filter(item => item !== type) : [...relations, type])} /><span>{snapshot.edges.find(edge => edge.type === type)?.label}<small>{type}</small></span></label>)}</div></details>}
  </section>;
});

function facetStatus(summary: string) {
  if (summary.startsWith("아직 만들지")) return "생성 대기";
  if (summary.startsWith("신고됨")) return "신고됨";
  if (summary.startsWith("근거 문서가 바뀌어")) return "갱신 대기";
  if (summary.startsWith("기록 없음 — 틀렸다는 신고")) return "확인 중";
  if (summary.startsWith("기록 없음")) return "근거 부족";
  return "요약 있음";
}
