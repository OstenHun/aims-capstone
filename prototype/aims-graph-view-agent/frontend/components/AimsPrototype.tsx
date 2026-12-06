"use client";

import Link from "next/link";
import {
  type FormEvent,
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
} from "react";

import { GraphSurface } from "@/components/GraphSurface";
import {
  claimGraphEventExecution,
  commandReducer,
  createGraphEventExecutionCursor,
  INITIAL_COMMAND_STATE,
} from "@/graph/commandState";
import { executeFocusSubgraphCommand } from "@/graph/executeCommand";
import {
  ACTIVE_GRAPH_GENERATION,
  AIMS_GRAPH_FIXTURE,
  RELATION_TYPES,
} from "@/graph/fixture";
import { initialRunState, runReducer } from "@/graph/runState";
import {
  AIMS_PROTOCOL_VERSION,
  type FocusSubgraphCommand,
  type GraphAdapter,
  type GraphTransitionOptions,
  type RendererKind,
} from "@/graph/types";
import { useReducedMotion } from "@/hooks/useReducedMotion";
import {
  runAgent,
  type AgentTransportMode,
} from "@/lib/agentClient";

const PATH_NODE_IDS = [
  "project-ams",
  "decision-metrics-retention",
  "technology-thanos",
  "rationale-long-term-retention",
  "document-ams-final-report",
];
const PATH_EDGE_IDS = [
  "ams-decision",
  "decision-thanos",
  "thanos-rationale",
  "rationale-document",
];
const PATH_RELATIONS = [
  "HAS_DECISION",
  "SELECTED_TECHNOLOGY",
  "EXPLAINED_BY",
  "DOCUMENTED_IN",
];

function commandId() {
  return crypto.randomUUID();
}

function transition(id: string, reducedMotion: boolean): GraphTransitionOptions {
  return {
    commandId: id,
    durationMs: reducedMotion ? 0 : 420,
    easing: "ease-in-out",
    reducedMotion,
  };
}

function canonicalCommand(): FocusSubgraphCommand {
  return {
    command_id: commandId(),
    op: "focus_subgraph",
    targets: { node_ids: PATH_NODE_IDS, edge_ids: PATH_EDGE_IDS },
    relation_types: PATH_RELATIONS,
    view: { fit: "targets", padding_px: 48 },
    emphasis: { dim_others: true, hide_unrelated_edges: true },
    transition: { duration_ms: 600 },
    fallback: "show_overview",
  };
}

const STATUS_LABEL: Record<string, string> = {
  idle: "대기",
  connecting: "연결 중",
  running: "실행 중",
  answering: "답변 생성 중",
  completed: "완료",
  cancelled: "취소됨",
  error: "오류",
};

export function AimsPrototype() {
  const reducedMotion = useReducedMotion();
  const adapterRef = useRef<GraphAdapter>(null);
  const abortRef = useRef<AbortController | null>(null);
  const executionCursorRef = useRef(createGraphEventExecutionCursor());
  const [renderer, setRenderer] = useState<RendererKind>("cytoscape");
  const [transport, setTransport] = useState<AgentTransportMode>("auto");
  const [rendererReady, setRendererReady] = useState(false);
  const [question, setQuestion] = useState(
    "AMS에서 Thanos를 왜 도입했어?",
  );
  const [lastQuestion, setLastQuestion] = useState("");
  const [selectedRelations, setSelectedRelations] = useState(
    () => new Set(RELATION_TYPES),
  );
  const [runState, dispatchRun] = useReducer(
    runReducer,
    ACTIVE_GRAPH_GENERATION,
    initialRunState,
  );
  const [commandState, dispatchCommand] = useReducer(
    commandReducer,
    INITIAL_COMMAND_STATE,
  );

  const busy = ["connecting", "running", "answering"].includes(runState.status);

  const executeCommand = useCallback(
    async (command: FocusSubgraphCommand, seq: number) => {
      const adapter = adapterRef.current;
      if (!adapter) {
        return;
      }
      dispatchCommand({ type: "begin", commandId: command.command_id, seq });
      try {
        const result = await executeFocusSubgraphCommand(
          adapter,
          command,
          reducedMotion,
        );
        dispatchCommand({ type: "finish", result });
      } catch (error) {
        dispatchCommand({
          type: "fail",
          commandId: command.command_id,
          message: error instanceof Error ? error.message : "그래프 명령 실행 실패",
        });
      }
    },
    [reducedMotion],
  );

  useEffect(() => {
    const command = runState.latestGraphCommand;
    const seq = runState.latestGraphCommandSeq;
    if (
      !command ||
      !adapterRef.current ||
      !claimGraphEventExecution(executionCursorRef.current, "command", seq)
    ) {
      return;
    }
    void executeCommand(command, seq);
  }, [executeCommand, rendererReady, runState.latestGraphCommand, runState.latestGraphCommandSeq]);

  useEffect(() => {
    const seq = runState.latestGraphNoopSeq;
    if (
      !runState.latestGraphNoop ||
      !adapterRef.current ||
      !claimGraphEventExecution(executionCursorRef.current, "noop", seq)
    ) {
      return;
    }
    const id = commandId();
    adapterRef.current.cancel("graph.noop");
    dispatchCommand({ type: "begin", commandId: id, seq });
    void adapterRef.current
      .reset(transition(id, reducedMotion))
      .then((result) => dispatchCommand({ type: "finish", result }))
      .catch((error: unknown) => dispatchCommand({
        type: "fail",
        commandId: id,
        message: error instanceof Error ? error.message : "overview reset 실패",
      }));
  }, [reducedMotion, rendererReady, runState.latestGraphNoop, runState.latestGraphNoopSeq]);

  useEffect(() => {
    return () => abortRef.current?.abort();
  }, []);

  const cancelCurrent = useCallback((message = "사용자가 실행을 취소했습니다.") => {
    abortRef.current?.abort();
    adapterRef.current?.cancel("cancelled");
    dispatchRun({ type: "cancel" });
    dispatchCommand({ type: "cancel", message });
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed) {
      return;
    }
    abortRef.current?.abort();
    adapterRef.current?.cancel("superseded");
    dispatchCommand({ type: "supersede", message: "새 질문이 이전 그래프 전환을 대체했습니다." });
    const controller = new AbortController();
    abortRef.current = controller;
    executionCursorRef.current = createGraphEventExecutionCursor();
    dispatchRun({ type: "submit", graphGeneration: ACTIVE_GRAPH_GENERATION });
    setLastQuestion(trimmed);

    try {
      await runAgent({
        request: {
          protocol_version: AIMS_PROTOCOL_VERSION,
          thread_id: "aims-poc-thread",
          question: trimmed,
          graph_generation: ACTIVE_GRAPH_GENERATION,
        },
        mode: transport,
        signal: controller.signal,
        onEvent: (agentEvent) => {
          if (abortRef.current === controller && !controller.signal.aborted) {
            dispatchRun({ type: "event", event: agentEvent });
          }
        },
        onFallback: (reason) => {
          if (abortRef.current === controller && !controller.signal.aborted) {
            dispatchRun({ type: "transport.fallback", reason });
          }
        },
      });
    } catch (error) {
      if (abortRef.current === controller && !controller.signal.aborted) {
        dispatchRun({
          type: "transport.error",
          message: error instanceof Error ? error.message : "SSE 실행 실패",
        });
      }
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
    }
  }

  async function runManualCommand(command: FocusSubgraphCommand) {
    await executeCommand(command, Date.now());
  }

  async function resetGraph() {
    const id = commandId();
    adapterRef.current?.cancel("reset");
    dispatchCommand({ type: "begin", commandId: id, seq: Date.now() });
    const result = await adapterRef.current?.reset(transition(id, reducedMotion));
    if (result) {
      dispatchCommand({ type: "finish", result });
    }
  }

  async function fitGraph() {
    const id = commandId();
    dispatchCommand({ type: "begin", commandId: id, seq: Date.now() });
    const result = await adapterRef.current?.fit(transition(id, reducedMotion));
    if (result) {
      dispatchCommand({ type: "finish", result });
    }
  }

  async function applyRelationFilter() {
    const id = commandId();
    const options = transition(id, reducedMotion);
    dispatchCommand({ type: "begin", commandId: id, seq: Date.now() });
    const result = await adapterRef.current?.filterRelations(
      [...selectedRelations],
      options,
    );
    if (result) {
      dispatchCommand({ type: "finish", result });
    }
  }

  function toggleRelation(relation: string) {
    setSelectedRelations((current) => {
      const next = new Set(current);
      if (next.has(relation)) next.delete(relation);
      else next.add(relation);
      return next;
    });
  }

  const latestCommandMessage = useMemo(
    () => commandState.history.at(-1)?.message,
    [commandState.history],
  );

  return (
    <main className="prototype-shell">
      <header className="topbar">
        <div>
          <p className="eyebrow">AIMS · PHASE 1 PROOF OF CONCEPT</p>
          <h1>Graph View Agent</h1>
          <p className="subtitle">질문 → canonical SSE → 그래프 명령 → 근거 답변</p>
        </div>
        <div className="topbar-actions">
          <Link className="secondary-link" href="/explore">탐색·근거 PoC</Link>
          <span className="generation-badge">{ACTIVE_GRAPH_GENERATION}</span>
          <Link className="secondary-link" href="/benchmark">성능 벤치마크</Link>
        </div>
      </header>

      <section className="workspace" aria-label="그래프와 에이전트 채팅 작업 영역">
        <section className="graph-panel" aria-labelledby="graph-title">
          <div className="panel-heading">
            <div>
              <p className="section-kicker">Knowledge graph</p>
              <h2 id="graph-title">AMS 의사결정 경로</h2>
            </div>
            <div className="field-inline">
              <label htmlFor="renderer">Renderer</label>
              <select
                id="renderer"
                value={renderer}
                onChange={(event) => {
                  adapterRef.current?.cancel("renderer changed");
                  executionCursorRef.current = createGraphEventExecutionCursor();
                  setRendererReady(false);
                  setRenderer(event.target.value as RendererKind);
                }}
              >
                <option value="cytoscape">Cytoscape.js (기본)</option>
                <option value="g6">AntV G6</option>
              </select>
            </div>
          </div>

          <div className="graph-stage">
            <GraphSurface
              key={renderer}
              ref={adapterRef}
              renderer={renderer}
              fixture={AIMS_GRAPH_FIXTURE}
              onReady={() => setRendererReady(true)}
              onUserInteraction={() => {
                if (commandState.status === "running") {
                  adapterRef.current?.cancel("user interaction");
                  dispatchCommand({
                    type: "cancel",
                    message: "직접 탐색이 진행 중 전환을 취소했습니다.",
                  });
                }
              }}
            />
            <div className="legend" aria-label="노드 유형 범례">
              {[
                ["project", "프로젝트"],
                ["decision", "결정"],
                ["technology", "기술"],
                ["rationale", "근거"],
                ["document", "문서"],
              ].map(([kind, label]) => (
                <span key={kind}><i className={`legend-dot ${kind}`} />{label}</span>
              ))}
            </div>
          </div>

          <div className="graph-controls" aria-label="그래프 제어">
            <button type="button" disabled={!rendererReady} onClick={() => void runManualCommand(canonicalCommand())}>
              AMS 경로 Focus
            </button>
            <button type="button" className="secondary" disabled={!rendererReady} onClick={() => void fitGraph()}>
              현재 그래프 Fit
            </button>
            <button type="button" className="secondary" disabled={!rendererReady} onClick={() => void resetGraph()}>
              Reset
            </button>
            <button
              type="button"
              className="danger"
              disabled={commandState.status !== "running"}
              onClick={() => {
                adapterRef.current?.cancel("cancelled");
                dispatchCommand({ type: "cancel", message: "그래프 전환을 취소했습니다." });
              }}
            >
              전환 취소
            </button>
          </div>

          <details className="filter-box">
            <summary>관계 필터</summary>
            <div className="relation-grid">
              {RELATION_TYPES.map((relation) => (
                <label key={relation}>
                  <input
                    type="checkbox"
                    checked={selectedRelations.has(relation)}
                    onChange={() => toggleRelation(relation)}
                  />
                  <span>{relation}</span>
                </label>
              ))}
            </div>
            <button type="button" className="secondary compact" disabled={!rendererReady} onClick={() => void applyRelationFilter()}>
              필터 적용
            </button>
          </details>

          <p className="sr-status" aria-live="polite">
            렌더러 {rendererReady ? "준비됨" : "준비 중"}. 그래프 명령 상태: {commandState.status}.
            {latestCommandMessage ? ` ${latestCommandMessage}` : ""}
          </p>
        </section>

        <aside className="chat-panel" aria-labelledby="chat-title">
          <div className="panel-heading chat-heading">
            <div>
              <p className="section-kicker">Agent stream</p>
              <h2 id="chat-title">근거 기반 질문</h2>
            </div>
            <span className={`status-pill ${runState.status}`}>
              {STATUS_LABEL[runState.status] ?? runState.status}
            </span>
          </div>

          <div className="transport-row">
            <label htmlFor="transport">연결 방식</label>
            <select
              id="transport"
              value={transport}
              onChange={(event) => setTransport(event.target.value as AgentTransportMode)}
              disabled={busy}
            >
              <option value="auto">Auto (실패 시 mock)</option>
              <option value="live">Live endpoint</option>
              <option value="mock">Deterministic mock</option>
            </select>
          </div>

          <div className="conversation" aria-live="polite" aria-busy={busy}>
            <div className="message assistant intro-message">
              <p>AMS 프로젝트의 결정 경로를 질문해 보세요. 답변과 동시에 관련 노드가 강조됩니다.</p>
            </div>
            {lastQuestion && (
              <div className="message user"><p>{lastQuestion}</p></div>
            )}
            {(runState.answerText || busy) && (
              <div className="message assistant">
                <p>{runState.answerText || "근거를 찾고 있습니다…"}</p>
              </div>
            )}
            {runState.transportNote && <p className="notice">{runState.transportNote}</p>}
            {runState.error && <p className="error-notice" role="alert">{runState.error}</p>}
            {runState.warnings.map((warning, index) => (
              <p className="warning-notice" key={`${warning}-${index}`}>{warning}</p>
            ))}
          </div>

          <div className="event-trace" aria-label="수신 이벤트 순서">
            <span>Event trace</span>
            <div>
              {runState.eventTypes.length === 0 ? (
                <em>아직 수신된 이벤트가 없습니다.</em>
              ) : (
                runState.eventTypes.map((type, index) => (
                  <code key={`${type}-${index}`}>{index + 1}. {type}</code>
                ))
              )}
            </div>
          </div>

          <form className="question-form" onSubmit={submit}>
            <label htmlFor="question">질문</label>
            <textarea
              id="question"
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              maxLength={4_000}
              rows={3}
              placeholder="AMS에서 Thanos를 왜 도입했어?"
            />
            <div className="example-row">
              <button
                type="button"
                className="text-button"
                onClick={() => setQuestion("AMS에서 Thanos를 왜 도입했어?")}
              >
                정상 경로 예시
              </button>
              <button
                type="button"
                className="text-button"
                onClick={() => setQuestion("missing 누락 대상을 보여줘")}
              >
                missing fallback 예시
              </button>
            </div>
            <div className="submit-row">
              <button type="submit" disabled={!question.trim()}>
                {busy ? "새 실행으로 교체" : "Agent 실행"}
              </button>
              <button type="button" className="danger" disabled={!busy} onClick={() => cancelCurrent()}>
                실행 취소
              </button>
            </div>
          </form>

          <footer className="protocol-note">
            POST <code>/v1/agent/runs</code> · <code>{AIMS_PROTOCOL_VERSION}</code>
            {reducedMotion && <span> · reduced-motion 적용</span>}
          </footer>
        </aside>
      </section>
    </main>
  );
}
