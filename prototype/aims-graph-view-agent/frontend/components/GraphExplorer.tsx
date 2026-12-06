"use client";

import "./archify-explorer.css";

import Link from "next/link";
import { guardedRestoreGraph } from "@/lib/guardedRestore";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { GraphSurface } from "@/components/GraphSurface";
import { ExplorerResults } from "@/components/ExplorerResults";
import { EXPLORER_NODE_COLORS, NODE_COLORS } from "@/graph/adapters/shared";
import { executeFocusSubgraphCommand } from "@/graph/executeCommand";
import type { GraphAdapter, GraphFixture, GraphTransitionOptions, NodeKind, RendererKind } from "@/graph/types";
import { useReducedMotion } from "@/hooks/useReducedMotion";
import { evidenceLabel, graphSearchMatches, relationDisplay, selectionTargets, visibleEdges, type EvidenceRef, type Selection } from "@/lib/explorerState";

type Viewport = { zoom: number; x: number; y: number };
type Source = { id: string; title: string; url: string; version: string; status: string; notion_verification?: string; excerpts?: { id: string; heading?: string; section_context?: string }[] };
type Provenance = { evidence_refs?: EvidenceRef[]; evidence_kind?: string; rationale?: string; limitation?: string; claim_status?: string };
type Snapshot = { dataset_id: string; generation: string; dataset_sha256: string; mode: string; graph: { nodes: (GraphFixture["nodes"][number] & Provenance)[]; edges: (GraphFixture["edges"][number] & Provenance)[] }; sources: Source[]; limitations: string[] };
type Evidence = { dataset_id: string; generation: string; dataset_sha256: string; mode: string; source: Source; excerpt: { id: string; text: string; heading?: string; section_context?: string }; limitations: string[]; original_url?: string };
type Context = { generation: string; hash: string; question: string; selection: Selection | null; relations: string[]; viewport: Viewport | null; scroll: number; focus: string; renderer: RendererKind; expanded?: string[] };
const MODES = {
  synthetic: { id: "aims-graph-view-poc-v1", generation: "aims-demo-2026-08-18", label: "합성 수용 시험" },
  real: { id: "amdb-infra-notion-v1", generation: "amdb-infra-2026-09-15-v1", label: "AMDB·인프라 실제 자료 (로컬)" },
};
type Mode = keyof typeof MODES;
const KINDS = new Set(["project", "decision", "rationale", "document", "technology", "topic"]);
const GRAPH_KIND_LEGEND: { kind: NodeKind; label: string }[] = [
  { kind: "project", label: "프로젝트" },
  { kind: "decision", label: "결정" },
  { kind: "technology", label: "기술" },
  { kind: "rationale", label: "근거" },
  { kind: "document", label: "문서" },
  { kind: "topic", label: "주제" },
];

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, { cache: "no-store", signal });
  if (!response.ok) throw new Error(`자료를 확인할 수 없습니다. (${response.status})`);
  return response.json() as Promise<T>;
}

export function GraphExplorer() {
  const [mode, setMode] = useState<Mode>("synthetic");
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [error, setError] = useState("");
  const [renderer, setRenderer] = useState<RendererKind>("cytoscape");
  const [appearance, setAppearance] = useState<"dark" | "light">("dark");
  const [nodeShape, setNodeShape] = useState<"circle" | "card" | "selected-card">("selected-card");
  const [ready, setReady] = useState(false);
  const [question, setQuestion] = useState("AMS는 어떤 장기 메트릭 저장 기술을 선택했어?");
  const [relations, setRelations] = useState<string[]>([]);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [evidenceError, setEvidenceError] = useState("");
  const [sourceView, setSourceView] = useState<Evidence | null>(null);
  const [viewport, setViewport] = useState<Viewport | null>(null);
  const [graphStatus, setGraphStatus] = useState("전체 보기");
  const [answer, setAnswer] = useState("");
  const [answerStatus, setAnswerStatus] = useState("대기");
  const [focusEdges, setFocusEdges] = useState<string[] | null>(null);
  const [pendingAnswer, setPendingAnswer] = useState(false);
  const [saved, setSaved] = useState<Context | null>(null);
  const [sourcePolicy, setSourcePolicy] = useState("ams-visible");
  const [search, setSearch] = useState("");
  const [filterSearch, setFilterSearch] = useState("");
  const [graphExpanded, setGraphExpanded] = useState(false);
  const [listOpen, setListOpen] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [blockedTask, setBlockedTask] = useState<{ edgeId: string; prompt: string } | null>(null);
  const graphRegion = useRef<HTMLDivElement>(null);
  const evidenceRegion = useRef<HTMLElement>(null);
  const adapter = useRef<GraphAdapter>(null);
  const epoch = useRef(0);
  const evidenceEpoch = useRef(0);
  const readyRestore = useRef<Context | null>(null);
  const returnFocus = useRef<HTMLElement | null>(null);
  const pendingUiRestore = useRef<{ context: Context; token: number } | null>(null);
  const pendingRendererRestore = useRef<{ relations: string[]; selection: Selection | null; viewport: Viewport | null } | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const reducedMotion = useReducedMotion();
  const options = useCallback((): GraphTransitionOptions => ({ commandId: crypto.randomUUID(), durationMs: 0, easing: "ease-in-out", reducedMotion: true }), []);
  const graph = useMemo<GraphFixture>(() => ({ nodes: (snapshot?.graph.nodes ?? []).map(n => ({ ...n, kind: KINDS.has(n.kind) ? n.kind : "topic" as NodeKind, summary: n.summary ?? "" })), edges: (snapshot?.graph.edges ?? []).map(e => ({ ...e, label: e.evidence_kind === "curated_topic_index" ? `${e.label} (편집 연결)` : e.evidence_kind === "inferred" ? `${e.label} (추론)` : e.label })) }), [snapshot]);
  const allRelations = useMemo(() => [...new Set(graph.edges.map(e => e.type))], [graph]);
  const shownEdges = useMemo(() => visibleEdges(graph, relations, focusEdges), [graph, relations, focusEdges]);
  const selected = selection?.kind === "node" ? snapshot?.graph.nodes.find(n => n.id === selection.id) : snapshot?.graph.edges.find(e => e.id === selection?.id);
  const matches = useMemo(() => graphSearchMatches({ nodes: graph.nodes, edges: shownEdges }, search), [graph.nodes, shownEdges, search]);
  const matchingRelations = useMemo(() => allRelations.filter(type => {
    const display = relationDisplay(graph, type);
    const query = filterSearch.trim().toLocaleLowerCase("ko");
    return !query || `${display.label} ${type}`.toLocaleLowerCase("ko").includes(query);
  }), [allRelations, filterSearch, graph]);
  const nodeById = useMemo(() => new Map(graph.nodes.map(node => [node.id, node])), [graph.nodes]);

  function capture(): Context {
    return { generation: snapshot!.generation, hash: snapshot!.dataset_sha256, question, selection, relations, viewport: adapter.current?.getViewport?.() ?? viewport, scroll: window.scrollY, focus: document.activeElement?.id ?? "", renderer, expanded: [...document.querySelectorAll<HTMLDetailsElement>(".explorer details[open]")].map(d => d.querySelector("summary")?.textContent ?? "") };
  }

  const userInteraction = useCallback(() => {
    epoch.current++;
    adapter.current?.cancel("user interaction");
    setGraphStatus(current => current.includes("자동") || current === "running" ? "cancelled · 사용자 탐색" : "사용자 탐색");
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const config = MODES[mode];
    // Clear the previous dataset before starting this external request; preserve the loading boundary.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setSnapshot(null); setError(""); setReady(false); setSelection(null); setEvidence([]); setEvidenceError(""); setSourceView(null); setFocusEdges(null); setAnswer(""); setAnswerStatus("대기"); setPendingAnswer(false); setSaved(null); setViewport(null); setBlockedTask(null);
    epoch.current++; evidenceEpoch.current++;
    void getJson<Snapshot>(`/v1/local/datasets/${config.id}/snapshot?${new URLSearchParams({ mode, generation: config.generation })}`, controller.signal).then(data => {
      if (data.dataset_id !== config.id || data.generation !== config.generation || data.mode !== mode) throw new Error("데이터 세대가 일치하지 않습니다.");
      if (controller.signal.aborted) return;
      setSnapshot(data);
      setRelations([...new Set(data.graph.edges.map(e => e.type))]);
      setGraphStatus("전체 보기");
      setQuestion(mode === "synthetic" ? "AMS는 어떤 장기 메트릭 저장 기술을 선택했어?" : "");
      try {
        const stored = JSON.parse(sessionStorage.getItem(`aims-explore:v2:${config.id}`) ?? "null") as Context | null;
        if (stored?.generation === data.generation && stored.hash === data.dataset_sha256) {
          readyRestore.current = stored; setRenderer(stored.renderer);
        } else readyRestore.current = null;
      } catch { readyRestore.current = null; }
    }).catch(() => { if (!controller.signal.aborted) setError("로컬 자료를 불러오지 못했습니다. API 실행과 로컬 자료 사용 설정을 확인해 주세요."); });
    return () => controller.abort();
  }, [mode, loadAttempt]);

  const resolve = useCallback(async (ref: EvidenceRef, policy = "ams-visible"): Promise<Evidence> => {
    if (!snapshot) throw new Error("자료를 확인할 수 없습니다.");
    const source = snapshot.sources.find(s => s.id === ref.source_id);
    const version = ref.source_version ?? source?.version;
    if (!source || !version) throw new Error("근거 참조를 확인할 수 없습니다.");
    const query = new URLSearchParams({ generation: snapshot.generation, dataset_sha256: snapshot.dataset_sha256, mode, version, ...(mode === "synthetic" ? { policy } : {}) });
    const result = await getJson<Evidence>(`/v1/local/datasets/${snapshot.dataset_id}/sources/${encodeURIComponent(ref.source_id)}/excerpts/${encodeURIComponent(ref.excerpt_id)}?${query}`);
    if (result.dataset_id !== snapshot.dataset_id || result.generation !== snapshot.generation || result.dataset_sha256 !== snapshot.dataset_sha256 || result.mode !== mode || result.source.id !== ref.source_id || result.excerpt.id !== ref.excerpt_id || result.source.version !== version) throw new Error("근거의 세대 또는 참조가 일치하지 않습니다.");
    return result;
  }, [snapshot, mode]);

  useEffect(() => {
    const current = ++evidenceEpoch.current;
    // Invalidate displayed evidence while the selection-specific external request is pending.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setEvidence([]); setEvidenceError("");
    if (!selection) return;
    const refs = selected?.evidence_refs;
    if (!refs?.length) { setEvidenceError("검증 가능한 근거 참조가 없습니다."); return; }
    void Promise.all(refs.map(ref => resolve(ref))).then(items => {
      if (current === evidenceEpoch.current) setEvidence(items);
    }).catch(() => { if (current === evidenceEpoch.current) setEvidenceError("근거를 확인할 수 없습니다. 다른 자료로 대체하지 않았습니다."); });
    // This is a shared request-generation counter, not a DOM ref; cleanup invalidates pending results.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    return () => { evidenceEpoch.current++; };
  }, [selection, selected, resolve]);

  const choose = useCallback((next: Selection, allowedRelations = relations) => {
    const targets = selectionTargets(graph, next);
    if (!targets) return;
    if (next.kind === "edge" && !graph.edges.some(e => e.id === next.id && allowedRelations.includes(e.type))) return;
    userInteraction(); setSelection(next); setFocusEdges(null);
    const token = epoch.current;
    void (async () => {
      await adapter.current?.dimUnrelated([], [], false, false, options());
      if (token !== epoch.current) return;
      await adapter.current?.filterRelations(allowedRelations.length ? allowedRelations : ["__none__"], options());
      if (token !== epoch.current) return;
      await adapter.current?.highlight(targets.nodes, targets.edges, options());
    })();
  }, [graph, relations, userInteraction, options]);

  const handleGraphReady = useCallback(() => {
    setReady(true);
    const pending = pendingRendererRestore.current;
    if (!pending) return;
    pendingRendererRestore.current = null;
    const token = epoch.current;
    requestAnimationFrame(() => {
      const currentAdapter = adapter.current;
      void guardedRestoreGraph({
        adapter: currentAdapter,
        isCurrent: () => epoch.current === token && adapter.current === currentAdapter,
        relationTypes: pending.relations,
        viewport: pending.viewport,
        targets: pending.selection ? selectionTargets(graph, pending.selection) : null,
        options,
        clearEmphasis: true,
      }).then(restored => {
        if (restored) setGraphStatus("renderer 전환 완료 · 선택·필터·viewport 복원");
      });
    });
  }, [graph, options]);

  function switchRenderer(next: RendererKind) {
    if (next === renderer) return;
    pendingRendererRestore.current = {
      relations: [...relations],
      selection,
      viewport: adapter.current?.getViewport?.() ?? viewport,
    };
    userInteraction();
    setReady(false);
    setRenderer(next);
    setGraphStatus("renderer 전환 중 · 선택·필터·viewport 복원");
  }

  function preparePresentationChange() {
    pendingRendererRestore.current = ready && snapshot ? {
      relations: [...relations], selection, viewport: adapter.current?.getViewport?.() ?? viewport,
    } : null;
    userInteraction();
    setReady(false);
  }

  function switchAppearance() {
    preparePresentationChange();
    setAppearance(current => current === "dark" ? "light" : "dark");
  }

  async function startTask(edgeId: string, prompt: string, restoreFilter = false) {
    const edge = graph.edges.find(item => item.id === edgeId);
    if (!edge) { setGraphStatus("현재 자료에 이 예시 과업이 없습니다. 목록에서 다른 항목을 선택하세요."); return; }
    if (!relations.includes(edge.type) && !restoreFilter) { setBlockedTask({ edgeId, prompt }); return; }
    const allowed = relations.includes(edge.type) ? relations : [...relations, edge.type];
    if (restoreFilter && !await filter(allowed)) return;
    setBlockedTask(null);
    setQuestion(prompt);
    choose({ kind: "edge", id: edgeId }, allowed);
  }

  function reveal(region: HTMLElement | null) {
    region?.scrollIntoView({ block: "start", behavior: "instant" });
    region?.focus({ preventScroll: true });
  }

  async function focusSelection() {
    if (!selection) return;
    const targets = selectionTargets(graph, selection);
    if (!targets) return;
    userInteraction();
    const token = epoch.current;
    // Only this explicit action changes the viewport; ordinary selection stays in place.
    await adapter.current?.focus(targets.nodes, options(), 1.1);
    if (token === epoch.current) reveal(graphRegion.current);
  }

  async function clearSelection() {
    userInteraction(); setSelection(null); setFocusEdges(null);
    const token = epoch.current;
    await adapter.current?.dimUnrelated([], [], false, false, options());
    if (token !== epoch.current) return;
    await adapter.current?.filterRelations(relations.length ? relations : ["__none__"], options());
    if (token === epoch.current) await adapter.current?.highlight([], [], options());
  }

  useEffect(() => {
    if (!ready || !snapshot) return;
    const restore = readyRestore.current;
    if (!restore) return;
    readyRestore.current = null;
    setQuestion(restore.question); setRelations(restore.relations.filter(r => allRelations.includes(r))); setSelection(restore.selection);
    const currentAdapter = adapter.current;
    const token = epoch.current;
    const valid = () => epoch.current === token && adapter.current === currentAdapter;
    void (async () => {
      const restored = await guardedRestoreGraph({ adapter: currentAdapter, isCurrent: valid, relationTypes: restore.relations, viewport: restore.viewport, targets: restore.selection ? selectionTargets(graph, restore.selection) : null, options });
      if (!restored) return;
      pendingUiRestore.current = { context: restore, token };
      setGraphStatus("저장한 탐색 복원");
    })();
  }, [ready, snapshot, allRelations, graph, options]);

  useEffect(() => {
    const pending = pendingUiRestore.current;
    if (!pending || pending.token !== epoch.current) return;
    if (pending.context.selection && !evidence.length && !evidenceError) return;
    pendingUiRestore.current = null;
    const context = pending.context;
    if (context.expanded) document.querySelectorAll<HTMLDetailsElement>(".explorer details").forEach(d => {
      d.open = context.expanded!.includes(d.querySelector("summary")?.textContent ?? "");
    });
    window.scrollTo(0, context.scroll);
    document.getElementById(context.focus)?.focus({ preventScroll: true });
  }, [evidence, evidenceError, graphStatus]);
  async function filter(next: string[]) {
    userInteraction(); setRelations(next); setFocusEdges(null); setBlockedTask(null);
    const token = epoch.current;
    await adapter.current?.dimUnrelated([], [], false, false, options());
    if (token !== epoch.current) return false;
    await adapter.current?.filterRelations(next.length ? next : ["__none__"], options());
    if (token !== epoch.current) return false;
    if (selection?.kind === "edge" && !graph.edges.some(e => e.id === selection.id && next.includes(e.type))) setSelection(null);
    return true;
  }

  async function overview() {
    userInteraction(); setRelations(allRelations); setSelection(null); setFocusEdges(null);
    await adapter.current?.reset(options()); setGraphStatus("전체 보기");
  }

  async function mockFocus(interrupt = false) {
    if (!adapter.current || !snapshot || mode !== "synthetic") return;
    setSaved(capture()); userInteraction();
    const token = epoch.current;
    const nodeIds = ["project-ams", "decision-metrics-retention", "technology-thanos"];
    const edgeIds = ["ams-decision", "decision-thanos"];
    const allowedEdges = edgeIds.filter(id => shownEdges.some(e => e.id === id));
    if (!allowedEdges.includes("decision-thanos")) {
      setGraphStatus("안전 중단 · 현재 관계 필터에서 모의 대상이 제외됨");
      return;
    }
    setFocusEdges(allowedEdges); setSelection({kind: "edge", id: "decision-thanos"});
    setGraphStatus("running · 자동 포커스"); setAnswer("[합성 모의 응답] AMS는 "); setAnswerStatus("answering"); setPendingAnswer(true);
    const currentAdapter = adapter.current;
    const wrapped: GraphAdapter = { ...currentAdapter, focus: async (...args) => {
      const running = currentAdapter.focus(...args);
      if (interrupt) requestAnimationFrame(() => {
        if (epoch.current === token) choose({ kind: "node", id: "cytoscape" });
      });
      return running;
    } };
    try {
      const result = await executeFocusSubgraphCommand(wrapped, {
        command_id: crypto.randomUUID(), op: "focus_subgraph", targets: { node_ids: nodeIds, edge_ids: allowedEdges },
        relation_types: relations.length ? relations : ["__none__"], view: { fit: "targets", padding_px: 48 },
        emphasis: { dim_others: true, hide_unrelated_edges: true }, transition: { duration_ms: 600 }, fallback: "show_overview",
      }, reducedMotion, () => epoch.current === token);
      if (epoch.current === token) setGraphStatus(`${result.status} · 자동 포커스`);
    } catch { if (epoch.current === token) setGraphStatus("failed · 그래프 전환 오류"); }
  }

  async function openSource(item: Evidence, trigger: HTMLElement) {
    returnFocus.current = trigger;
    const token = ++evidenceEpoch.current;
    setEvidenceError("");
    try {
      const checked = await resolve({ source_id: item.source.id, excerpt_id: item.excerpt.id, source_version: item.source.version }, sourcePolicy);
      if (token !== evidenceEpoch.current) return;
      setSourceView(checked);
    } catch { if (token === evidenceEpoch.current) setEvidenceError("원문을 확인할 수 없습니다. 로컬 resolver가 요청을 거부했습니다."); }
  }

  useEffect(() => {
    if (sourceView) dialog.current?.showModal();
    else dialog.current?.close();
  }, [sourceView]);

  function closeSource() {
    evidenceEpoch.current++;
    dialog.current?.close(); setSourceView(null);
    returnFocus.current?.focus({ preventScroll: true });
  }

  function saveContext() {
    if (!snapshot) return;
    const context = capture(); setSaved(context);
    sessionStorage.setItem(`aims-explore:v2:${snapshot.dataset_id}`, JSON.stringify(context));
    setGraphStatus("탐색 저장됨 · 새로고침 후 복원");
  }

  function toggleGraphSize() {
    setGraphExpanded(current => !current);
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
      void adapter.current?.fit(options());
    }));
  }

  async function restoreContext() {
    if (!saved || saved.generation !== snapshot?.generation || saved.hash !== snapshot.dataset_sha256) return;
    userInteraction(); setQuestion(saved.question); setRelations(saved.relations); setSelection(saved.selection); setFocusEdges(null);
    const currentAdapter = adapter.current;
    const token = epoch.current;
    const valid = () => epoch.current === token && adapter.current === currentAdapter;
    const restored = await guardedRestoreGraph({ adapter: currentAdapter, isCurrent: valid, relationTypes: saved.relations, viewport: saved.viewport, targets: saved.selection ? selectionTargets(graph, saved.selection) : null, options, clearEmphasis: true });
    if (!restored) return;
    pendingUiRestore.current = { context: saved, token };
    setGraphStatus("이전 탐색 복원");
  }

  return <main className="prototype-shell explorer knowledge-explorer archify-explorer" data-theme={appearance}>
    <header className="knowledge-header">
      <div className="knowledge-brand"><span className="knowledge-mark" aria-hidden="true">A</span><div><p className="eyebrow">AOLDA · AIMS KNOWLEDGE MAP</p><h1>지식의 연결을 따라 답을 검증하세요</h1><p className="subtitle">그래프에서 맥락을 고르고, 대화에서 근거와 원문을 확인합니다.</p></div></div>
      <div className="knowledge-header-actions"><button type="button" className="secondary" disabled={!!snapshot && !ready} onClick={switchAppearance} aria-label={appearance === "dark" ? "밝은 테마로 전환" : "어두운 테마로 전환"}>{appearance === "dark" ? "☼ 밝게" : "☾ 어둡게"}</button><Link href="/" className="secondary-link">기존 SSE 데모</Link></div>
    </header>
    <a href="#explore-question" className="skip-link">AI 대화로 건너뛰기</a>
    <section className="knowledge-command" aria-label="탐색 시작">
      <div className="knowledge-search"><label className="sr-only" htmlFor="explore-search">지식 검색</label><span aria-hidden="true">⌕</span><input id="explore-search" name="knowledge-search" type="search" autoComplete="off" value={search} onChange={e => { setSearch(e.target.value); setListOpen(!!e.target.value.trim()); }} placeholder="주제, 기술, 문서 검색…" aria-controls="explorer-results" />{search && <button className="secondary search-clear" onClick={() => { setSearch(""); setListOpen(false); document.getElementById("explore-search")?.focus(); }}>검색 지우기</button>}</div>
      <div className="explorer-mode"><label htmlFor="dataset-mode">자료</label><select id="dataset-mode" value={mode} onChange={e => { userInteraction(); evidenceEpoch.current++; setSelection(null); setEvidence([]); setEvidenceError(""); setMode(e.target.value as Mode); setSearch(""); setFilterSearch(""); setListOpen(false); }}><option value="synthetic">{MODES.synthetic.label}</option><option value="real">{MODES.real.label}</option></select><label htmlFor="explorer-renderer">렌더러</label><select id="explorer-renderer" value={renderer} onChange={e => switchRenderer(e.target.value as RendererKind)}><option value="cytoscape">Cytoscape.js · 기본</option><option value="g6">AntV G6 · 비교</option></select></div>
    </section>
    {error && <div className="error-notice"><p role="alert">{error}</p><button className="secondary" onClick={() => setLoadAttempt(value => value + 1)}>자료 다시 불러오기</button></div>}
    {!snapshot && !error && <p role="status">로컬 자료 확인 중…</p>}
    {snapshot && <>
      <details className="explorer-list" open={listOpen} onToggle={e => setListOpen(e.currentTarget.open)}>
        <summary>{search.trim() ? "검색 결과" : "목록에서 찾기"}<span role="status">{search.trim() ? "검색 일치 " : ""}{matches.nodes.length}개 자료·기술 · {matches.edges.length}개 관계</span></summary>
        <div id="explorer-results"><ExplorerResults matches={matches} graph={graph} selection={selection} ready={ready} searching={!!search.trim()} onSelect={choose} /></div>
      </details>
      <div className={`explorer-layout knowledge-layout${graphExpanded ? " is-expanded" : ""}`}>
      <section className="explorer-graph knowledge-graph" aria-label="그래프 탐색">
        <div className="knowledge-panel-heading"><div><p className="section-kicker">KNOWLEDGE GRAPH</p><h2>연결 지도</h2></div><div className="knowledge-panel-actions"><label className="diagram-shape-control">노드 <select aria-label="노드 표시" value={nodeShape} disabled={!ready} onChange={e => { preparePresentationChange(); setNodeShape(e.target.value as typeof nodeShape); }}><option value="selected-card">선택만 카드</option><option value="circle">모두 원형</option><option value="card">모두 카드</option></select></label><p>전체 {graph.nodes.length}개 노드 · 표시 {shownEdges.length}개 관계</p><button className="secondary graph-layout-toggle" type="button" aria-pressed={graphExpanded} onClick={toggleGraphSize}>{graphExpanded ? "대화 나란히 보기" : "그래프 넓게 보기"}</button></div></div>
        <div className="task-shortcuts" aria-label="예시 과업">{mode === "real" ? <><button disabled={!ready} onClick={() => startTask("R01", "AMDB 설계 근거 찾기")}>AMDB 설계</button><button disabled={!ready} onClick={() => startTask("R18", "복구 단계 근거 찾기")}>복구 단계</button><button disabled={!ready} onClick={() => startTask("R13", "메트릭 비교 근거 찾기")}>메트릭 비교</button></> : <><button disabled={!ready} onClick={() => startTask("decision-thanos", "장기 메트릭 저장 기술 선택 근거 찾기")}>기술 선택 근거</button><button disabled={!ready} onClick={() => startTask("rationale-document", "장기 보존 근거 원문 찾기")}>원문 근거</button></>}</div>
        {blockedTask && <div className="task-feedback"><p role="status">이 과업의 관계가 현재 필터에서 제외되어 있습니다.</p><button className="secondary" onClick={() => void startTask(blockedTask.edgeId, blockedTask.prompt, true)}>필요한 관계를 포함해 보기</button><button className="secondary" onClick={() => setBlockedTask(null)}>닫기</button></div>}
        <div ref={graphRegion} id="explorer-map" className="explorer-stage" tabIndex={0} aria-label="그래프 이동: 방향키, 확대 축소: 더하기 빼기" onKeyDown={e => { if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "+", "-"].includes(e.key)) { e.preventDefault(); userInteraction(); if (e.key === "+" || e.key === "-") void adapter.current?.zoomBy?.(e.key === "+" ? 1.2 : 1 / 1.2); else void adapter.current?.panBy?.(e.key === "ArrowLeft" ? -40 : e.key === "ArrowRight" ? 40 : 0, e.key === "ArrowUp" ? -40 : e.key === "ArrowDown" ? 40 : 0); } }}>
          <GraphSurface key={`${snapshot.dataset_id}:${renderer}:${appearance}:${nodeShape}`} ref={adapter} fixture={graph} renderer={renderer} appearance={appearance} presentation="diagram" nodeShape={nodeShape} expandedNodeId={selection?.kind === "node" ? selection.id : null} onReady={handleGraphReady} onSelect={choose} onUserInteraction={userInteraction} onViewportChange={setViewport} />
          <div className="diagram-navigation" role="group" aria-label="그래프 화면 조절"><button className="secondary" disabled={!ready} onClick={() => { userInteraction(); void adapter.current?.zoomBy?.(1 / 1.2); }} aria-label="그래프 축소">−</button><button className="secondary diagram-scale" disabled={!ready} onClick={() => void overview()} aria-label="그래프 전체 보기">{viewport ? `${Math.round(viewport.zoom * 100)}%` : "전체 보기"}</button><button className="secondary" disabled={!ready} onClick={() => { userInteraction(); void adapter.current?.zoomBy?.(1.2); }} aria-label="그래프 확대">+</button></div>
        </div>
        <div className="graph-selection-summary">
          {selected ? <><div><p className="section-kicker">선택한 {selection?.kind === "node" ? "항목" : "관계"}</p><h3>{"source" in selected ? `${nodeById.get(selected.source)?.label ?? selected.source} → ${selected.label} → ${nodeById.get(selected.target)?.label ?? selected.target}` : selected.label}</h3><p>{"summary" in selected ? selected.summary : selected.rationale ?? "관계의 출처와 근거를 확인하세요."}</p></div><div className="selection-actions"><button onClick={() => reveal(evidenceRegion.current)}>선택 근거 보기</button><button className="secondary" onClick={() => void focusSelection()}>선택 확대</button><button className="secondary" onClick={clearSelection}>선택 해제</button></div></> : <p>노드나 관계를 선택하세요. {viewport && viewport.zoom < .75 ? "작게 보이면 위의 ‘목록에서 찾기’를 이용하거나 지도를 확대할 수 있습니다." : "선택한 항목의 제목과 요약이 여기에 표시됩니다."}</p>}
        </div>
        <ul className="knowledge-graph-legend" aria-label="노드 색상 안내">{GRAPH_KIND_LEGEND.map(({ kind, label }) => <li key={kind}><span aria-hidden="true" style={{ backgroundColor: (appearance === "light" ? EXPLORER_NODE_COLORS : NODE_COLORS)[kind] }} />{label}</li>)}</ul>
        <div className="graph-controls knowledge-graph-controls"><button disabled={!ready} onClick={() => void overview()}>전체 보기</button><button className="secondary" disabled={!ready} onClick={() => { userInteraction(); void adapter.current?.zoomBy?.(1.2); }}>확대 +</button><button className="secondary" disabled={!ready} onClick={() => { userInteraction(); void adapter.current?.zoomBy?.(1 / 1.2); }}>축소 −</button><button className="secondary" id="save-exploration" disabled={!ready} onClick={saveContext}>탐색 저장</button><button className="secondary" disabled={!saved || !ready} onClick={() => void restoreContext()}>이전 탐색</button></div>
        <p role="status" className="explorer-status">렌더러 {ready ? "준비됨" : "준비 중"} · {graphStatus}</p>
        <details className="explorer-tools" aria-label="관계 필터와 진단"><summary>관계 필터 · {relations.length}/{allRelations.length}개 · 탐색 정보</summary>
        <details className="explorer-filters"><summary>관계 필터 · {relations.length}/{allRelations.length}개 선택</summary><div className="graph-controls"><button disabled={!ready} onClick={() => void filter(allRelations)}>모두 선택</button><button disabled={!ready} onClick={() => void filter([])}>모두 해제</button></div><label className="filter-search" htmlFor="filter-search">필터 찾기<input id="filter-search" type="search" value={filterSearch} onChange={e => setFilterSearch(e.target.value)} placeholder="설명 또는 영문 타입" /></label><div className="relation-grid">{matchingRelations.map(type => { const display = relationDisplay(graph, type); return <label key={type}><input type="checkbox" checked={relations.includes(type)} disabled={!ready} onChange={() => void filter(relations.includes(type) ? relations.filter(r => r !== type) : [...relations, type])} /><span>{display.label} <small>{display.count}개 · {type}</small></span></label>; })}</div></details>
        <details className="dataset-details"><summary>데이터 식별, viewport, 한계</summary><p>{snapshot.dataset_id} · {snapshot.generation}</p><p>SHA-256: {snapshot.dataset_sha256}</p><output className="viewport-readout" aria-label="현재 viewport">zoom {viewport?.zoom.toFixed(3) ?? "—"} · x {viewport?.x.toFixed(2) ?? "—"} · y {viewport?.y.toFixed(2) ?? "—"}</output><p>{mode === "real" ? "unverified · 과거 기록과 설계 제안 · QA 환경의 한계. 현재 운영 상태·정량 개선율·조직 승인을 입증하지 않습니다. Notion 원문 전체와 특정 revision의 완전성은 미확인입니다." : "합성 fixture v1.1.0 · simulated approval only · 실제 ACL 검증 아님"}</p></details>
        </details>
      </section><aside ref={evidenceRegion} id="explorer-evidence" tabIndex={-1} className="explorer-evidence knowledge-chat" aria-label="AIMS Assistant 대화와 선택 근거">
        <div className="evidence-heading"><div><p className="section-kicker">AIMS ASSISTANT</p><h2>선택 맥락과 근거</h2></div><span className="connection-pill">AI 연결 전 · 탐색 데모</span></div>
        <button className="secondary graph-return" onClick={() => reveal(graphRegion.current)}>지도로 돌아가기</button>
        <p className="connection-note">외부 전송 없음 · 로컬 데이터와 합성 응답만 표시</p>
        <div className="knowledge-conversation" aria-live="polite">
          {question && <article className="knowledge-message user"><span>나</span><p>{question}</p></article>}
          <article className="knowledge-message assistant"><span>AIMS · 로컬 데모</span>
            {!selected && <p>지도나 목록에서 항목을 선택하면 맥락과 검증 가능한 근거를 이곳에서 확인할 수 있습니다.</p>}
            {selected && <><h3>{"source" in selected ? `${nodeById.get(selected.source)?.label ?? selected.source} → ${selected.label} → ${nodeById.get(selected.target)?.label ?? selected.target}` : selected.label}</h3><p>{"summary" in selected ? selected.summary : selected.rationale ?? "선택한 관계의 근거를 확인하세요."}</p><p className="claim-line">{evidenceLabel(selected.evidence_kind, selection?.kind ?? "node")} · {selected.claim_status ?? "합성 시험"}</p>{selected.limitation && <p className="warning-notice">한계: {selected.limitation}</p>}{answer && <p>{answer}</p>}<details><summary>내부 식별자와 기술 정보</summary><code>{selection?.id}</code><p>{"source" in selected ? `${selected.source} → ${selected.target} · ${selected.type}` : selected.kind}</p></details></>}
          </article>
          {evidenceError && <p role="alert" className="error-notice">{evidenceError}</p>}
          {selection && !evidence.length && !evidenceError && <p role="status">근거 확인 중…</p>}
          {evidence.map((item, index) => <article className="evidence-card knowledge-citation" key={`${item.source.id}:${item.excerpt.id}`}><div className="citation-number">{index + 1}</div><div><h3>{item.source.title}</h3><p>{item.excerpt.heading} {item.excerpt.section_context}</p><blockquote>{item.excerpt.text}</blockquote><div className="citation-actions">{selection && <button className="secondary" onClick={() => { choose(selection); reveal(graphRegion.current); }}>그래프에서 보기</button>}<button id={`source-link:${item.source.id}:${item.excerpt.id}`} onClick={e => void openSource(item, e.currentTarget)}>원문 확인</button></div><details><summary>출처 상태와 식별자</summary><p>{item.source.id} / {item.excerpt.id} · {item.source.version}</p><p>{item.source.status} {mode === "real" && "· unverified · 과거 기록 / QA 범위 / 원문 revision 완전성 미확인"}</p></details>{mode === "real" && <details><summary>같은 문서의 추가 발췌</summary><p>선택 관계의 직접 근거와 구분해 문서 문맥을 확인합니다.</p><ul>{snapshot.sources.find(s => s.id === item.source.id)?.excerpts?.map(excerpt => <li key={excerpt.id}><button onClick={e => void openSource({ ...item, excerpt: { ...excerpt, text: "" } }, e.currentTarget)}>{item.source.id}/{excerpt.id} · {excerpt.heading ?? "발췌"}</button></li>)}</ul></details>}</div></article>)}
        </div>
        <form className="knowledge-composer" onSubmit={e => { e.preventDefault(); if (mode === "synthetic") void mockFocus(); }}><label htmlFor="explore-question">질문 메모</label><textarea id="explore-question" value={question} onChange={e => setQuestion(e.target.value)} rows={3} placeholder="선택한 맥락에 대해 질문하세요" /><div><span>실제 AI 연결 전 · 브라우저 로컬 메모</span><button disabled={!ready || mode !== "synthetic"} type="submit">합성 데모 실행</button></div></form>
        {mode === "synthetic" && <details className="mock-driver"><summary>QA용 합성 이벤트와 원문 정책</summary><div className="graph-controls"><button disabled={!ready || reducedMotion} onClick={() => void mockFocus(true)}>전환 중 선택 시험</button><button disabled={!pendingAnswer} onClick={() => { setAnswer(text => `${text}Thanos를 선택했습니다. 학기 이후 추이 분석을 위한 장기 보존 필요성에 따른 합성 응답입니다.`); setAnswerStatus("completed"); setPendingAnswer(false); }}>남은 답변 조각 전달</button></div><p>답변 상태: {answerStatus}</p><label htmlFor="source-policy">합성 원문 재확인 정책</label><select id="source-policy" value={sourcePolicy} onChange={e => setSourcePolicy(e.target.value)}><option value="ams-visible">ams-visible</option><option value="ams-revoked">ams-revoked (원문 재열기 거부)</option><option value="unavailable">unavailable</option></select></details>}
      </aside></div>
    </>}
    <dialog ref={dialog} className="source-dialog" onCancel={e => { e.preventDefault(); closeSource(); }} aria-label="원문 확인">
      {sourceView && <><button onClick={closeSource} autoFocus>그래프 맥락으로 돌아가기</button><h2>{sourceView.source.title}</h2><p>{sourceView.source.id} / {sourceView.excerpt.id} · {sourceView.source.version}</p><p>{mode === "synthetic" ? "합성 원문 · 로컬 resolver · 외부 요청 없음" : "로컬에 보관한 선택 발췌 · unverified · 과거 기록 · QA 범위 한계"}</p><p className="source-url">{sourceView.original_url ?? sourceView.source.url}</p><p>{sourceView.excerpt.heading} {sourceView.excerpt.section_context}</p><blockquote>{sourceView.excerpt.text}</blockquote>{mode === "real" && <><a href={sourceView.source.url} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">Notion 원문 새 탭에서 열기</a><p>인증·현재 열람 권한은 Notion에서 확인합니다. 블록 ID와 특정 revision이 없으므로 페이지 수준 링크입니다. 확인 뒤 이 탭으로 돌아오세요.</p></>}</>}
    </dialog>
  </main>;
}
