"use client";

import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
} from "react";
import { DIAGRAM_CARD, DIAGRAM_THEME, diagramCardImage, diagramNodeLabel, diagramPosition } from "@/graph/adapters/diagramStyle";

import type {
  GraphAdapter,
  GraphCommandResult,
  GraphTransitionOptions,
  GraphViewport,
} from "@/graph/types";
import {
  adapterResult,
  emphasisElementStates,
  EXPLORER_NODE_COLORS,
  NODE_COLORS,
  relatedEdgeIds,
  type GraphRendererProps,
} from "@/graph/adapters/shared";

type G6Instance = import("@antv/g6").Graph;
type CancellableAnimation = { cancel: () => void };

export const G6Graph = forwardRef<GraphAdapter, GraphRendererProps>(
  function G6Graph({ fixture, appearance = "dark", presentation = "network", nodeShape = "card", expandedNodeId, onReady, onVisualChange, onSelect, onViewportChange }, forwardedRef) {
    const containerRef = useRef<HTMLDivElement>(null);
    const graphRef = useRef<G6Instance | null>(null);
    const generationRef = useRef(0);
    const animationsRef = useRef(new Set<CancellableAnimation>());
    const viewportAnimatingRef = useRef(false);
    const filteredEdgesRef = useRef(new Set<string>());
    const unrelatedEdgesRef = useRef(new Set<string>());
    const onReadyRef = useRef(onReady);
    const onVisualChangeRef = useRef(onVisualChange);
    const onSelectRef = useRef(onSelect);
    const onViewportChangeRef = useRef(onViewportChange);
    const expandedNodeIdRef = useRef(expandedNodeId);
    const drawnExpandedNodeRef = useRef<string | null>(null);

    onReadyRef.current = onReady;
    onVisualChangeRef.current = onVisualChange;
    onSelectRef.current = onSelect;
    onViewportChangeRef.current = onViewportChange;
    expandedNodeIdRef.current = expandedNodeId;

    const updateExpandedNode = useCallback(async (graph: G6Instance) => {
      if (presentation !== "diagram" || nodeShape !== "selected-card" || fixture.nodes.length >= 1_000) return;
      const next = fixture.nodes.find(node => node.id === expandedNodeIdRef.current)?.id ?? null;
      const previous = drawnExpandedNodeRef.current;
      if (previous === next) return;
      const theme = DIAGRAM_THEME[appearance];
      graph.updateNodeData(fixture.nodes.filter(node => node.id === previous || node.id === next).map(node => {
        const expanded = node.id === next;
        return { id: node.id, type: expanded ? "rect" : "circle", style: {
          size: expanded ? [DIAGRAM_CARD.width, DIAGRAM_CARD.height] : 38,
          radius: expanded ? 7 : 0, labelText: expanded ? "" : diagramNodeLabel(node.label),
          labelFill: theme.text, labelFontSize: 16, labelBackground: true,
          labelBackgroundFill: theme.canvas, labelBackgroundPadding: [4, 6, 4, 6],
          icon: expanded, iconSrc: expanded ? diagramCardImage(node, appearance) : "",
          iconWidth: DIAGRAM_CARD.width, iconHeight: DIAGRAM_CARD.height,
        } };
      }));
      drawnExpandedNodeRef.current = next;
      await graph.draw();
    }, [appearance, fixture, nodeShape, presentation]);

    const readViewport = (graph: G6Instance): GraphViewport => {
      // getPosition() is in canvas units in G6 5.1.1. Keep the adapter's
      // pan contract in viewport pixels, matching Cytoscape.
      const position = graph.getViewportByCanvas([0, 0]);
      return { zoom: graph.getZoom(), x: position[0], y: position[1] };
    };

    useEffect(() => {
      let disposed = false;
      let resizeObserver: ResizeObserver | undefined;

      async function mount() {
        if (!containerRef.current) {
          return;
        }
        const { Graph, GraphEvent, NodeEvent, EdgeEvent } = await import("@antv/g6");
        if (disposed || !containerRef.current) {
          return;
        }
        const scaleMode = fixture.nodes.length >= 1_000;
        const cards = presentation === "diagram" && nodeShape === "card" && !scaleMode;
        const theme = DIAGRAM_THEME[appearance];
        const graph = new Graph({
          container: containerRef.current,
          data: {
            nodes: fixture.nodes.map((node, index) => ({
              id: node.id,
              data: { kind: node.kind, summary: node.summary },
              style: {
                x: node.x ?? (index % 5) * 180,
                y: node.y ?? Math.floor(index / 5) * 150,
                size: cards ? [DIAGRAM_CARD.width, DIAGRAM_CARD.height] : presentation === "diagram" ? 38 : appearance === "light" ? 42 : 34,
                fill: presentation === "diagram" ? theme.canvas : appearance === "light" ? EXPLORER_NODE_COLORS[node.kind] : NODE_COLORS[node.kind],
                stroke: presentation === "diagram" ? (appearance === "light" ? EXPLORER_NODE_COLORS[node.kind] : NODE_COLORS[node.kind]) : appearance === "light" ? "#ffffff" : "#e2e8f0",
                lineWidth: cards ? 1.2 : presentation === "diagram" ? 2 : appearance === "light" ? 3 : 1.5,
                labelText: scaleMode || cards ? "" : presentation === "diagram" ? diagramNodeLabel(node.label) : node.label,
                labelFill: appearance === "light" ? "#191f28" : "#e2e8f0",
                labelFontSize: appearance === "light" ? 18 : 12,
                labelFontWeight: appearance === "light" ? 700 : 600,
                ...(appearance === "light" ? {
                  labelBackground: true,
                  labelBackgroundFill: "#ffffff",
                  labelBackgroundPadding: [4, 6, 4, 6],
                  labelBackgroundRadius: 6,
                  labelWordWrap: true,
                  labelMaxWidth: 145,
                  labelMaxLines: 2,
                } : {}),
                labelPlacement: "top",
                ...(presentation === "diagram" && !scaleMode ? diagramPosition(node, index) : {}),
                ...(cards ? {
                  radius: 7, iconSrc: diagramCardImage(node, appearance),
                  iconWidth: DIAGRAM_CARD.width, iconHeight: DIAGRAM_CARD.height,
                } : presentation === "diagram" ? {
                  labelFill: theme.text, labelFontSize: 16, labelBackground: true,
                  labelBackgroundFill: theme.canvas, labelBackgroundPadding: [4, 6, 4, 6],
                  labelWordWrap: true, labelMaxWidth: 220, labelMaxLines: 2,
                } : {}),
              },
            })),
            edges: fixture.edges.map((edge) => ({
              id: edge.id,
              source: edge.source,
              target: edge.target,
              data: { type: edge.type },
              style: {
                stroke: "#64748b",
                lineWidth: appearance === "light" ? 3 : 2,
                increasedLineWidthForHitTesting: 12,
                endArrow: !scaleMode,
                labelText: scaleMode ? "" : edge.label,
                labelFill: appearance === "light" ? "#334155" : "#cbd5e1",
                labelFontSize: appearance === "light" ? 14 : 9,
                ...(appearance === "light" ? {
                  labelBackground: true,
                  labelBackgroundFill: "#ffffff",
                  labelBackgroundPadding: [3, 5, 3, 5],
                  labelBackgroundRadius: 5,
                } : {}),
                ...(presentation === "diagram" ? {
                  stroke: theme.arrow, lineWidth: 1.5, labelFill: theme.muted, labelFontSize: 10,
                  labelOffsetY: -9, labelBackground: true, labelBackgroundFill: theme.canvas,
                  labelBackgroundPadding: [3, 4, 3, 4], labelAutoRotate: false, radius: 6, router: { type: "shortest-path" as const },
                } : {}),
              },
            })),
          },
          node: {
            ...(cards ? { type: "rect" } : {}),
            state: {
              highlighted: {
                stroke: presentation === "diagram" ? theme.emphasis : appearance === "light" ? "#0064ff" : "#f8fafc",
                lineWidth: appearance === "light" ? 5 : 4,
                opacity: 1,
              },
              dimmed: { opacity: appearance === "light" ? 0.18 : 0.12 },
            },
          },
          edge: {
            ...(cards ? { type: "polyline" } : {}),
            state: {
              highlighted: {
                stroke: presentation === "diagram" ? theme.emphasis : appearance === "light" ? "#0064ff" : "#f8fafc",
                lineWidth: 4,
                opacity: 1,
              },
              dimmed: { opacity: appearance === "light" ? 0.18 : 0.12 },
            },
          },
          behaviors: ["drag-canvas", "zoom-canvas", "drag-element"],
          zoomRange: [0.08, 4],
          padding: 42,
          animation: scaleMode || nodeShape === "selected-card"
            ? false
            : { duration: 180, easing: "ease-in-out" },
        });
        graph.on(GraphEvent.BEFORE_ANIMATE, (event) => {
          if (
            (event as unknown as { animationType?: string }).animationType ===
            "transform"
          ) {
            viewportAnimatingRef.current = true;
          }
          const animation = (event as unknown as { animation?: CancellableAnimation })
            .animation;
          if (animation && typeof animation.cancel === "function") {
            animationsRef.current.add(animation);
          }
        });
        graph.on(GraphEvent.AFTER_ANIMATE, (event) => {
          if (
            (event as unknown as { animationType?: string }).animationType ===
            "transform"
          ) {
            viewportAnimatingRef.current = false;
          }
          const animation = (event as unknown as { animation?: CancellableAnimation })
            .animation;
          if (animation && typeof animation.cancel === "function") {
            animationsRef.current.delete(animation);
          }
        });
        graph.on(NodeEvent.CLICK, (event) => {
          const id = String((event as { target?: { id?: string } }).target?.id ?? "");
          if (id) onSelectRef.current?.({ kind: "node", id });
        });
        graph.on(EdgeEvent.CLICK, (event) => {
          const id = String((event as { target?: { id?: string } }).target?.id ?? "");
          if (id) onSelectRef.current?.({ kind: "edge", id });
        });
        await graph.render();
        await graph.fitView({ when: "always", direction: "both" }, false);
        if (disposed) {
          graph.destroy();
          return;
        }
        graphRef.current = graph;
        drawnExpandedNodeRef.current = null;
        await updateExpandedNode(graph);
        if (disposed) return;
        onReadyRef.current?.("g6");
        graph.on(GraphEvent.AFTER_TRANSFORM, () => {
          if (graphRef.current === graph) {
            onViewportChangeRef.current?.(readViewport(graph));
          }
        });
        onViewportChangeRef.current?.(readViewport(graph));

        resizeObserver = new ResizeObserver(() => graph.resize());
        resizeObserver.observe(containerRef.current);
      }

      void mount();
      return () => {
        disposed = true;
        resizeObserver?.disconnect();
        graphRef.current?.destroy();
        graphRef.current = null;
      };
    }, [fixture, appearance, presentation, nodeShape, updateExpandedNode]);

    useEffect(() => {
      const graph = graphRef.current;
      if (graph) void updateExpandedNode(graph);
    }, [expandedNodeId, updateExpandedNode]);

    const statusFor = (
      generation: number,
    ): GraphCommandResult["status"] =>
      generation === generationRef.current ? "completed" : "superseded";

    const animationFor = (options: GraphTransitionOptions) =>
      options.reducedMotion || options.durationMs <= 0
        ? false
        : { duration: options.durationMs, easing: options.easing };

    const applyVisibility = useCallback(async (options: GraphTransitionOptions) => {
      const graph = graphRef.current;
      if (!graph) {
        return;
      }
      const visibility = Object.fromEntries(
        fixture.edges.map((edge) => [
          edge.id,
          filteredEdgesRef.current.has(edge.id) ||
          unrelatedEdgesRef.current.has(edge.id)
            ? "hidden"
            : "visible",
        ]),
      ) as Record<string, "visible" | "hidden">;
      await graph.setElementVisibility(
        visibility,
        !options.reducedMotion && options.durationMs > 0,
      );
    }, [fixture]);

    useImperativeHandle(
      forwardedRef,
      (): GraphAdapter => ({
        renderer: "g6",
        getViewport() {
          return graphRef.current ? readViewport(graphRef.current) : null;
        },
        async setViewport(view) {
          const graph = graphRef.current;
          if (!graph) return;
          await graph.zoomTo(view.zoom, false);
          const current = graph.getViewportByCanvas([0, 0]);
          await graph.translateBy([view.x - current[0], view.y - current[1]], false);
          onViewportChangeRef.current?.(readViewport(graph));
        },
        async panBy(x, y) {
          const graph = graphRef.current;
          if (!graph) return;
          await graph.translateBy([x, y], false);
          onViewportChangeRef.current?.(readViewport(graph));
        },
        async zoomBy(factor) {
          const graph = graphRef.current;
          if (!graph) return;
          await graph.zoomBy(factor, false);
          onViewportChangeRef.current?.(readViewport(graph));
        },
        async focus(nodeIds, options, zoom) {
          const graph = graphRef.current;
          if (!graph) {
            return adapterResult(options, "failed", nodeIds, [], "그래프가 준비되지 않았습니다.");
          }
          const generation = generationRef.current;
          const nodeSet = new Set(fixture.nodes.map((node) => node.id));
          const valid = nodeIds.filter((id) => nodeSet.has(id));
          const missing = nodeIds.filter((id) => !nodeSet.has(id));
          if (valid.length === 0) {
            return adapterResult(options, "failed", missing);
          }
          onVisualChangeRef.current?.(options.commandId);
          await graph.focusElement(valid, animationFor(options));
          if (generation !== generationRef.current) {
            return adapterResult(options, "superseded", missing);
          }
          if (zoom !== undefined) {
            await graph.zoomTo(zoom, animationFor(options));
            if (generation !== generationRef.current) {
              return adapterResult(options, "superseded", missing);
            }
          }
          return adapterResult(options, statusFor(generation), missing);
        },
        async fit(options) {
          const graph = graphRef.current;
          if (!graph) {
            return adapterResult(options, "failed");
          }
          const generation = generationRef.current;
          onVisualChangeRef.current?.(options.commandId);
          await graph.fitView({ when: "always", direction: "both" }, animationFor(options));
          return adapterResult(options, statusFor(generation));
        },
        async highlight(nodeIds, edgeIds, options) {
          const graph = graphRef.current;
          if (!graph) {
            return adapterResult(options, "failed", nodeIds, edgeIds);
          }
          const generation = generationRef.current;
          const nodeSet = new Set(fixture.nodes.map((node) => node.id));
          const edgeSet = new Set(fixture.edges.map((edge) => edge.id));
          const validNodes = nodeIds.filter((id) => nodeSet.has(id));
          const validEdges = edgeIds.filter((id) => edgeSet.has(id));
          const state: Record<string, string[]> = {};
          for (const node of fixture.nodes) {
            state[node.id] = validNodes.includes(node.id) ? ["highlighted"] : [];
          }
          for (const edge of fixture.edges) {
            state[edge.id] = validEdges.includes(edge.id) ? ["highlighted"] : [];
          }
          await graph.setElementState(state, !options.reducedMotion);
          if (generation !== generationRef.current) {
            return adapterResult(options, "superseded");
          }
          onVisualChangeRef.current?.(options.commandId);
          return adapterResult(
            options,
            statusFor(generation),
            nodeIds.filter((id) => !nodeSet.has(id)),
            edgeIds.filter((id) => !edgeSet.has(id)),
          );
        },
        async dimUnrelated(
          nodeIds,
          edgeIds,
          enabled,
          hideUnrelatedEdges,
          options,
        ) {
          const graph = graphRef.current;
          if (!graph) {
            return adapterResult(options, "failed", nodeIds, edgeIds);
          }
          const generation = generationRef.current;
          const keepEdges = relatedEdgeIds(fixture, nodeIds, edgeIds);
          const state = emphasisElementStates(fixture, nodeIds, edgeIds, enabled);
          await graph.setElementState(state, !options.reducedMotion);
          if (generation !== generationRef.current) {
            return adapterResult(options, "superseded");
          }
          unrelatedEdgesRef.current =
            enabled && hideUnrelatedEdges
              ? new Set(
                  fixture.edges
                    .filter((edge) => !keepEdges.has(edge.id))
                    .map((edge) => edge.id),
                )
              : new Set();
          await applyVisibility(options);
          onVisualChangeRef.current?.(options.commandId);
          return adapterResult(options);
        },
        async filterRelations(relationTypes, options) {
          if (!graphRef.current) {
            return adapterResult(options, "failed");
          }
          const allowed = new Set(relationTypes);
          filteredEdgesRef.current =
            allowed.size === 0
              ? new Set()
              : new Set(
                  fixture.edges
                    .filter((edge) => !allowed.has(edge.type))
                    .map((edge) => edge.id),
                );
          await applyVisibility(options);
          onVisualChangeRef.current?.(options.commandId);
          return adapterResult(options);
        },
        async reset(options) {
          const graph = graphRef.current;
          if (!graph) {
            return adapterResult(options, "failed");
          }
          const generation = generationRef.current;
          filteredEdgesRef.current = new Set();
          unrelatedEdgesRef.current = new Set();
          const state = Object.fromEntries(
            [...fixture.nodes, ...fixture.edges].map((element) => [element.id, []]),
          );
          await graph.setElementState(state, false);
          if (generation !== generationRef.current) {
            return adapterResult(options, "superseded");
          }
          await applyVisibility(options);
          if (generation !== generationRef.current) {
            return adapterResult(options, "superseded");
          }
          onVisualChangeRef.current?.(options.commandId);
          await graph.fitView({ when: "always", direction: "both" }, animationFor(options));
          return adapterResult(options, statusFor(generation));
        },
        cancel() {
          generationRef.current += 1;
          const graph = graphRef.current;
          // A zero-distance non-animated transform asks G6's viewport
          // controller to cancel and resolve any in-flight camera landmark.
          if (graph && viewportAnimatingRef.current) {
            viewportAnimatingRef.current = false;
            void graph.translateBy([0, 0], false).catch(() => undefined);
          }
          for (const animation of animationsRef.current) {
            animation.cancel();
          }
          animationsRef.current.clear();
          graph?.stopLayout();
        },
      }),
      [fixture, applyVisibility],
    );

    return (
      <div
        ref={containerRef}
        className="graph-renderer"
        role="img"
        aria-label="AMS 기술 선택 의사결정 지식 그래프 (AntV G6)"
      />
    );
  },
);
