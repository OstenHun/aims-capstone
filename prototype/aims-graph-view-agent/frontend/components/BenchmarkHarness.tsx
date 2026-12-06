"use client";

import Link from "next/link";
import { useMemo, useRef, useState } from "react";

import { GraphSurface } from "@/components/GraphSurface";
import { executeFocusSubgraphCommand } from "@/graph/executeCommand";
import {
  fixtureForTier,
  SCALE_TIERS,
  type ScaleTierId,
} from "@/graph/scaleFixture";
import type {
  FocusSubgraphCommand,
  GraphAdapter,
  RendererKind,
} from "@/graph/types";
import { useReducedMotion } from "@/hooks/useReducedMotion";

interface BenchmarkResult {
  initialRenderMs: number;
  commandFirstChangeMs: number;
  animationCompletionMs: number;
  approximateFps: number;
  longFrames: number;
}

interface ReplayResult {
  completed: number;
  failed: number;
  elapsedMs: number;
  domElementsBefore: number;
  domElementsAfter: number;
  heapDeltaBytes: number | null;
}

const TARGETS: Record<ScaleTierId, BenchmarkResult> = {
  small: { initialRenderMs: 1_200, commandFirstChangeMs: 100, animationCompletionMs: 1_200, approximateFps: 45, longFrames: 3 },
  medium: { initialRenderMs: 2_500, commandFirstChangeMs: 100, animationCompletionMs: 1_600, approximateFps: 50, longFrames: 6 },
  large: { initialRenderMs: 5_000, commandFirstChangeMs: 250, animationCompletionMs: 2_500, approximateFps: 30, longFrames: 12 },
};

function benchmarkCommand(fixture: ReturnType<typeof fixtureForTier>): FocusSubgraphCommand {
  return {
    command_id: crypto.randomUUID(),
    op: "focus_subgraph",
    targets: {
      node_ids: fixture.nodes.slice(0, 5).map((node) => node.id),
      edge_ids: fixture.edges.slice(0, 4).map((edge) => edge.id),
    },
    relation_types: Array.from(new Set(fixture.edges.slice(0, 4).map((edge) => edge.type))),
    view: { fit: "targets", padding_px: 48 },
    emphasis: { dim_others: true, hide_unrelated_edges: true },
    transition: { duration_ms: 600 },
    fallback: "show_overview",
  };
}

export function BenchmarkHarness() {
  const reducedMotion = useReducedMotion();
  const adapterRef = useRef<GraphAdapter>(null);
  // Benchmark instrumentation intentionally measures from render entry, before effects.
  // eslint-disable-next-line react-hooks/purity
  const mountStartRef = useRef(performance.now());
  const firstChangeStartRef = useRef<number | null>(null);
  const firstChangeResolveRef = useRef<((value: number) => void) | null>(null);
  const [renderer, setRenderer] = useState<RendererKind>("cytoscape");
  const [tier, setTier] = useState<ScaleTierId>("small");
  const [renderKey, setRenderKey] = useState(0);
  const [ready, setReady] = useState(false);
  const [initialRenderMs, setInitialRenderMs] = useState<number | null>(null);
  const [result, setResult] = useState<BenchmarkResult | null>(null);
  const [replayResult, setReplayResult] = useState<ReplayResult | null>(null);
  const [running, setRunning] = useState(false);
  const fixture = useMemo(() => fixtureForTier(tier), [tier]);

  function remount(nextRenderer: RendererKind, nextTier: ScaleTierId) {
    adapterRef.current?.cancel("benchmark config changed");
    mountStartRef.current = performance.now();
    setRenderer(nextRenderer);
    setTier(nextTier);
    setReady(false);
    setInitialRenderMs(null);
    setResult(null);
    setReplayResult(null);
    setRenderKey((value) => value + 1);
  }

  async function runBenchmark() {
    const adapter = adapterRef.current;
    if (!adapter || !ready || running) return;
    setRunning(true);
    setResult(null);
    const command = benchmarkCommand(fixture);
    const started = performance.now();
    firstChangeStartRef.current = started;
    const firstChange = new Promise<number>((resolve) => {
      firstChangeResolveRef.current = resolve;
    });

    let frames = 0;
    let longFrames = 0;
    let lastFrame = started;
    let sampling = true;
    let animationFrame = 0;
    const sample = (now: number) => {
      const delta = now - lastFrame;
      if (delta > 50) longFrames += 1;
      frames += 1;
      lastFrame = now;
      if (sampling) animationFrame = requestAnimationFrame(sample);
    };
    animationFrame = requestAnimationFrame(sample);

    try {
      await executeFocusSubgraphCommand(adapter, command, reducedMotion);
      const completed = performance.now();
      sampling = false;
      cancelAnimationFrame(animationFrame);
      const firstChangedAt = await Promise.race([
        firstChange,
        new Promise<number>((resolve) => window.setTimeout(() => resolve(completed), 1_000)),
      ]);
      const elapsed = Math.max(completed - started, 1);
      setResult({
        initialRenderMs: initialRenderMs ?? 0,
        commandFirstChangeMs: firstChangedAt - started,
        animationCompletionMs: elapsed,
        approximateFps: (frames * 1_000) / elapsed,
        longFrames,
      });
    } finally {
      sampling = false;
      cancelAnimationFrame(animationFrame);
      firstChangeResolveRef.current = null;
      firstChangeStartRef.current = null;
      setRunning(false);
    }
  }

  async function runReplaySmoke() {
    const adapter = adapterRef.current;
    if (!adapter || !ready || running) return;
    setRunning(true);
    setReplayResult(null);
    const stage = document.querySelector(".benchmark-stage");
    const domElementsBefore = stage?.querySelectorAll("*").length ?? 0;
    const memory = performance as Performance & {
      memory?: { usedJSHeapSize: number };
    };
    const heapBefore = memory.memory?.usedJSHeapSize;
    const started = performance.now();
    let completed = 0;
    let failed = 0;
    try {
      for (let index = 0; index < 100; index += 1) {
        const command = benchmarkCommand(fixture);
        command.transition.duration_ms = 0;
        const outcome = await executeFocusSubgraphCommand(adapter, command, true);
        if (outcome.status === "completed") completed += 1;
        else failed += 1;
      }
      await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
      const heapAfter = memory.memory?.usedJSHeapSize;
      setReplayResult({
        completed,
        failed,
        elapsedMs: performance.now() - started,
        domElementsBefore,
        domElementsAfter: stage?.querySelectorAll("*").length ?? 0,
        heapDeltaBytes:
          heapBefore === undefined || heapAfter === undefined
            ? null
            : heapAfter - heapBefore,
      });
    } finally {
      setRunning(false);
    }
  }

  const targets = TARGETS[tier];
  const rows = result
    ? [
        ["Initial render", result.initialRenderMs, `≤ ${targets.initialRenderMs} ms`, result.initialRenderMs <= targets.initialRenderMs],
        ["Command → first change", result.commandFirstChangeMs, `≤ ${targets.commandFirstChangeMs} ms`, result.commandFirstChangeMs <= targets.commandFirstChangeMs],
        ["Animation completion", result.animationCompletionMs, `≤ ${targets.animationCompletionMs} ms`, result.animationCompletionMs <= targets.animationCompletionMs],
        ["Approx. FPS", result.approximateFps, `≥ ${targets.approximateFps}`, result.approximateFps >= targets.approximateFps],
        ["Long frames (>50 ms)", result.longFrames, `≤ ${targets.longFrames}`, result.longFrames <= targets.longFrames],
      ] as const
    : [];

  return (
    <main className="benchmark-page">
      <header className="benchmark-header">
        <div>
          <p className="eyebrow">DETERMINISTIC BROWSER HARNESS</p>
          <h1>Graph renderer benchmark</h1>
          <p className="subtitle">목표값과 현재 브라우저에서 측정한 값을 분리해 표시합니다.</p>
        </div>
        <Link href="/">← PoC로 돌아가기</Link>
      </header>

      <div className="benchmark-grid">
        <aside className="benchmark-controls">
          <label>
            Renderer
            <select value={renderer} onChange={(event) => remount(event.target.value as RendererKind, tier)}>
              <option value="cytoscape">Cytoscape.js</option>
              <option value="g6">AntV G6</option>
            </select>
          </label>
          <label>
            Fixture tier
            <select value={tier} onChange={(event) => remount(renderer, event.target.value as ScaleTierId)}>
              {SCALE_TIERS.map((candidate) => <option key={candidate.id} value={candidate.id}>{candidate.label}</option>)}
            </select>
          </label>
          <p className="benchmark-note">
            seed 고정 fixture · preset 좌표 · 5개 노드 focus · 600 ms 전환
          </p>
          {tier === "large" && (
            <p className="warning-notice">
              5,000/15,000 tier의 1차 gate는 탭 freeze/crash 없이 렌더와 명령을 완료하는 것입니다. 숫자 기준은 탐색 지표로 기록합니다.
            </p>
          )}
          <p className="benchmark-note">
            상태: {ready ? "renderer ready" : "rendering…"}<br />
            최초 렌더: {initialRenderMs === null ? "—" : `${initialRenderMs.toFixed(1)} ms`}
          </p>
          <button type="button" disabled={!ready || running} onClick={() => void runBenchmark()}>
            {running ? "측정 중…" : "명령 성능 측정"}
          </button>
          <button className="secondary" type="button" disabled={!ready || running} onClick={() => void runReplaySmoke()}>
            100회 reduced-motion replay
          </button>
        </aside>

        <section>
          <div className="benchmark-stage">
            <GraphSurface
              key={`${renderer}-${tier}-${renderKey}`}
              ref={adapterRef}
              renderer={renderer}
              fixture={fixture}
              onReady={() => {
                const elapsed = performance.now() - mountStartRef.current;
                setInitialRenderMs(elapsed);
                setReady(true);
              }}
              onVisualChange={() => {
                if (firstChangeStartRef.current !== null && firstChangeResolveRef.current) {
                  firstChangeResolveRef.current(performance.now());
                  firstChangeResolveRef.current = null;
                }
              }}
            />
          </div>
          <div className="benchmark-results">
            <h2>Target vs measured</h2>
            {result ? (
              <table>
                <thead><tr><th>Metric</th><th>Measured</th><th>PoC target</th><th>Result</th></tr></thead>
                <tbody>
                  {rows.map(([label, measured, target, passed]) => (
                    <tr key={label}>
                      <td>{label}</td>
                      <td>{Number(measured).toFixed(1)}</td>
                      <td>{target}</td>
                      <td className={passed ? "pass" : "fail"}>{passed ? "PASS" : "CHECK"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <p className="benchmark-note">아직 명령 측정값이 없습니다.</p>}
            <p className="benchmark-note">
              FPS/long frame은 requestAnimationFrame 간격 기반 근사치입니다. DevTools와 백그라운드 탭 상태가 결과에 영향을 줍니다.
            </p>
            <h2>100회 replay smoke</h2>
            {replayResult ? (
              <p className="benchmark-note">
                완료 {replayResult.completed}/100 · 실패 {replayResult.failed} · {replayResult.elapsedMs.toFixed(1)} ms<br />
                DOM descendants {replayResult.domElementsBefore} → {replayResult.domElementsAfter} · heap delta {replayResult.heapDeltaBytes === null ? "browser 미지원" : `${(replayResult.heapDeltaBytes / 1_048_576).toFixed(2)} MiB`}
              </p>
            ) : <p className="benchmark-note">아직 replay smoke를 실행하지 않았습니다.</p>}
            <p className="benchmark-note">
              DOM count 안정성과 선택적 `performance.memory` 변화는 누수 징후를 찾는 smoke signal입니다. 정밀 heap 누수 판정은 Chrome allocation profile과 반복 GC 전후 snapshot이 필요합니다.
            </p>
          </div>
        </section>
      </div>
    </main>
  );
}
