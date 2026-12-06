"use client";

import cytoscape, {
  type Core,
  type ElementDefinition,
  type StylesheetJson,
} from "cytoscape";
import {
  forwardRef,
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
  EXPLORER_NODE_COLORS,
  NODE_COLORS,
  relatedEdgeIds,
  type GraphRendererProps,
} from "@/graph/adapters/shared";

const STYLES: StylesheetJson = [
  {
    selector: "node",
    style: {
      "background-color": "data(color)",
      "border-color": "#e2e8f0",
      "border-width": 1.5,
      color: "#e2e8f0",
      label: "data(label)",
      "font-family": "Inter, Pretendard, system-ui, sans-serif",
      "font-size": 12,
      "font-weight": 600,
      "min-zoomed-font-size": 8,
      "text-background-color": "#0f172a",
      "text-background-opacity": 0.86,
      "text-background-padding": "4px",
      "text-background-shape": "roundrectangle",
      "text-margin-y": -26,
      height: 34,
      width: 34,
      "transition-property": "opacity, border-width, border-color, width, height",
      "transition-duration": 180,
    },
  },
  {
    selector: "edge",
    style: {
      "curve-style": "bezier",
      "line-color": "#64748b",
      "target-arrow-color": "#64748b",
      "target-arrow-shape": "triangle",
      "arrow-scale": 0.9,
      color: "#cbd5e1",
      label: "data(label)",
      "font-family": "Inter, Pretendard, system-ui, sans-serif",
      "font-size": 9,
      "min-zoomed-font-size": 7,
      "text-background-color": "#0f172a",
      "text-background-opacity": 0.7,
      "text-background-padding": "2px",
      width: 2,
      "transition-property": "opacity, line-color, target-arrow-color, width",
      "transition-duration": 180,
    },
  },
  {
    selector: ".is-highlighted",
    style: {
      "border-color": "#f8fafc",
      "border-width": 4,
      opacity: 1,
      "z-index": 20,
    },
  },
  {
    selector: "edge.is-highlighted",
    style: {
      "line-color": "#f8fafc",
      "target-arrow-color": "#f8fafc",
      width: 4,
      opacity: 1,
    },
  },
  {
    selector: ".is-dimmed",
    style: { opacity: 0.12 },
  },
  {
    selector: "edge.is-filtered, edge.is-unrelated-hidden",
    style: { display: "none" },
  },
];

const LIGHT_STYLES: StylesheetJson = [
  {
    selector: "node",
    style: {
      "border-color": "#ffffff",
      "border-width": 3,
      color: "#191f28",
      "font-size": 18,
      "font-weight": 700,
      "min-zoomed-font-size": 9,
      "text-wrap": "wrap",
      "text-overflow-wrap": "anywhere",
      "text-max-width": "145px",
      "text-background-color": "#ffffff",
      "text-background-opacity": 1,
      "text-background-padding": "6px",
      "text-border-color": "#dbe5f0",
      "text-border-width": 1,
      "text-margin-y": -50,
      height: 42,
      width: 42,
    },
  },
  {
    selector: "edge",
    style: {
      "line-color": "#64748b",
      "target-arrow-color": "#64748b",
      "arrow-scale": 1.1,
      color: "#334155",
      "font-size": 14,
      "font-weight": 700,
      "min-zoomed-font-size": 8,
      "text-background-color": "#ffffff",
      "text-background-opacity": 1,
      "text-background-padding": "4px",
      width: 3,
    },
  },
  { selector: ".is-highlighted", style: { "border-color": "#0064ff", "border-width": 5 } },
  {
    selector: "edge.is-highlighted",
    style: { "line-color": "#0064ff", "target-arrow-color": "#0064ff", width: 4 },
  },
  { selector: ".is-dimmed", style: { opacity: 0.18 } },
];

// Large snapshots use level-of-detail styling: overview elements stay cheap,
// while the focused path restores labels and arrows.
const SCALE_STYLES: StylesheetJson = [
  { selector: "node", style: { label: "", "transition-duration": 0 } },
  { selector: "node.is-highlighted", style: { label: "data(label)" } },
  {
    selector: "edge",
    style: {
      "curve-style": "straight",
      label: "",
      "target-arrow-shape": "none",
      "transition-duration": 0,
    },
  },
  {
    selector: "edge.is-highlighted",
    style: { label: "data(label)", "target-arrow-shape": "triangle" },
  },
];

function toElements(fixture: GraphRendererProps["fixture"], appearance: "dark" | "light", cards: boolean, diagram: boolean): ElementDefinition[] {
  return [
    ...fixture.nodes.map((node, index) => ({
      group: "nodes" as const,
      data: {
        ...node,
        ...(diagram ? { diagramLabel: diagramNodeLabel(node.label) } : {}),
        color: appearance === "light" ? EXPLORER_NODE_COLORS[node.kind] : NODE_COLORS[node.kind],
        ...(cards ? { cardImage: diagramCardImage(node, appearance) } : {}),
      },
      position: diagram ? diagramPosition(node, index) : {
        x: node.x ?? (index % 5) * 180,
        y: node.y ?? Math.floor(index / 5) * 150,
      },
    })),
    ...fixture.edges.map((edge) => ({
      group: "edges" as const,
      data: edge,
    })),
  ];
}

export const CytoscapeGraph = forwardRef<GraphAdapter, GraphRendererProps>(
  function CytoscapeGraph({ fixture, appearance = "dark", presentation = "network", nodeShape = "card", expandedNodeId, onReady, onVisualChange, onSelect, onViewportChange }, forwardedRef) {
    const containerRef = useRef<HTMLDivElement>(null);
    const graphRef = useRef<Core | null>(null);
    const generationRef = useRef(0);
    const pendingRef = useRef(new Set<() => void>());
    const onReadyRef = useRef(onReady);
    const onVisualChangeRef = useRef(onVisualChange);
    const onSelectRef = useRef(onSelect);
    const onViewportChangeRef = useRef(onViewportChange);

    onReadyRef.current = onReady;
    onVisualChangeRef.current = onVisualChange;
    onSelectRef.current = onSelect;
    onViewportChangeRef.current = onViewportChange;

    const readViewport = (graph: Core): GraphViewport => {
      const pan = graph.pan();
      return { zoom: graph.zoom(), x: pan.x, y: pan.y };
    };

    useEffect(() => {
      if (!containerRef.current) {
        return;
      }
      const scaleMode = fixture.nodes.length >= 1_000;
      const cards = presentation === "diagram" && nodeShape === "card" && !scaleMode;
      const theme = DIAGRAM_THEME[appearance];
      const diagramStyles: StylesheetJson = presentation === "diagram" ? [
        ...(cards ? [{ selector: "node", style: {
          shape: "round-rectangle" as const, width: DIAGRAM_CARD.width, height: DIAGRAM_CARD.height,
          "background-color": theme.canvas, "background-image": "data(cardImage)", "background-fit": "contain" as const,
          "border-color": "data(color)", "border-width": 1.2, label: "", "text-margin-y": 0,
        } }] : [{ selector: "node", style: {
          "background-color": theme.canvas, "border-color": "data(color)", "border-width": 2,
          width: 38, height: 38, color: theme.text, "font-size": 16,
          label: "data(diagramLabel)", "text-wrap": "wrap" as const, "text-max-width": "230px", "min-zoomed-font-size": 8,
          "text-background-color": theme.canvas, "text-background-opacity": 1, "text-border-width": 0, "text-margin-y": -34,
        } }]),
        ...(!scaleMode && nodeShape === "selected-card" ? [{ selector: "node", style: { "transition-duration": 0 } }, { selector: "node.is-expanded", style: {
          shape: "round-rectangle" as const, width: DIAGRAM_CARD.width, height: DIAGRAM_CARD.height,
          "background-image": "data(cardImage)", "background-fit": "contain" as const,
          label: "", "text-margin-y": 0,
        } }] : []),
        { selector: "edge", style: { "curve-style": cards ? "round-taxi" : "bezier", "taxi-direction": "auto", "taxi-turn": "50%", width: 1.5,
          "line-color": theme.arrow, "target-arrow-color": theme.arrow, color: theme.muted,
          "font-size": 10, "font-weight": 500, "text-background-color": theme.canvas, "text-background-opacity": 1,
          "text-background-padding": "4px", "text-margin-y": -9 } },
        { selector: "node.is-highlighted", style: { "border-color": theme.emphasis, "border-width": 3 } },
        { selector: "edge.is-highlighted", style: { "line-color": theme.emphasis, "target-arrow-color": theme.emphasis, width: 2.5 } },
      ] : [];
      const graph = cytoscape({
        container: containerRef.current,
        elements: toElements(fixture, appearance, cards, presentation === "diagram" && !scaleMode),
        style: [...STYLES, ...(appearance === "light" ? LIGHT_STYLES : []), ...diagramStyles, ...(scaleMode ? SCALE_STYLES : [])],
        layout: { name: "preset", fit: true, padding: 42 },
        minZoom: 0.08,
        maxZoom: 4,
        textureOnViewport: scaleMode,
      });
      graphRef.current = graph;
      onReadyRef.current?.("cytoscape");
      graph.on("tap", "node", (event) => onSelectRef.current?.({ kind: "node", id: event.target.id() }));
      graph.on("tap", "edge", (event) => onSelectRef.current?.({ kind: "edge", id: event.target.id() }));
      graph.on("pan zoom", () => onViewportChangeRef.current?.(readViewport(graph)));
      onViewportChangeRef.current?.(readViewport(graph));

      const observer = new ResizeObserver(() => {
        graph.resize();
      });
      observer.observe(containerRef.current);

      return () => {
        observer.disconnect();
        graph.destroy();
        graphRef.current = null;
      };
    }, [fixture, appearance, presentation, nodeShape]);

    useEffect(() => {
      const graph = graphRef.current;
      if (!graph || presentation !== "diagram" || nodeShape !== "selected-card" || fixture.nodes.length >= 1_000) return;
      graph.batch(() => {
        graph.nodes().removeClass("is-expanded");
        const node = fixture.nodes.find(item => item.id === expandedNodeId);
        if (node) graph.getElementById(node.id).data("cardImage", diagramCardImage(node, appearance)).addClass("is-expanded");
      });
    }, [expandedNodeId, fixture, appearance, presentation, nodeShape]);

    const settlePending = () => {
      for (const settle of Array.from(pendingRef.current)) {
        settle();
      }
    };

    const runAnimation = async (
      options: GraphTransitionOptions,
      start: (graph: Core, complete: () => void) => void,
    ): Promise<GraphCommandResult["status"]> => {
      const graph = graphRef.current;
      if (!graph) {
        return "failed";
      }
      const generation = generationRef.current;
      onVisualChangeRef.current?.(options.commandId);

      if (options.reducedMotion || options.durationMs <= 0) {
        start(graph, () => undefined);
        return generation === generationRef.current ? "completed" : "superseded";
      }

      await new Promise<void>((resolve) => {
        let done = false;
        const timer = window.setTimeout(settle, options.durationMs + 120);
        function settle() {
          if (done) {
            return;
          }
          done = true;
          window.clearTimeout(timer);
          pendingRef.current.delete(settle);
          resolve();
        }
        pendingRef.current.add(settle);
        start(graph, settle);
      });
      return generation === generationRef.current ? "completed" : "superseded";
    };

    useImperativeHandle(
      forwardedRef,
      (): GraphAdapter => ({
        renderer: "cytoscape",
        getViewport() {
          return graphRef.current ? readViewport(graphRef.current) : null;
        },
        async setViewport(view) {
          const graph = graphRef.current;
          if (!graph) return;
          graph.pan({ x: view.x, y: view.y });
          graph.zoom(view.zoom);
          onViewportChangeRef.current?.(readViewport(graph));
        },
        async panBy(x, y) {
          const graph = graphRef.current;
          if (!graph) return;
          const pan = graph.pan();
          graph.pan({ x: pan.x + x, y: pan.y + y });
          onViewportChangeRef.current?.(readViewport(graph));
        },
        async zoomBy(factor) {
          const graph = graphRef.current;
          if (!graph) return;
          graph.zoom(graph.zoom() * factor);
          onViewportChangeRef.current?.(readViewport(graph));
        },
        async focus(nodeIds, options, zoom, padding = 48) {
          const graph = graphRef.current;
          if (!graph) {
            return adapterResult(options, "failed", nodeIds, [], "그래프가 준비되지 않았습니다.");
          }
          const valid = nodeIds.filter((id) => graph.getElementById(id).isNode());
          const missing = nodeIds.filter((id) => !valid.includes(id));
          if (valid.length === 0) {
            return adapterResult(options, "failed", missing);
          }
          let collection = graph.collection();
          for (const id of valid) {
            collection = collection.merge(graph.getElementById(id));
          }
          const status = await runAnimation(options, (core, complete) => {
            if (options.reducedMotion || options.durationMs <= 0) {
              core.fit(collection, padding);
              if (zoom !== undefined) {
                core.zoom(zoom);
                core.center(collection);
              }
              complete();
              return;
            }
            core.animate(
              zoom === undefined
                ? { fit: { eles: collection, padding } }
                : { center: { eles: collection }, zoom },
              {
                duration: options.durationMs,
                easing: options.easing,
                queue: false,
                complete,
              },
            );
          });
          return adapterResult(options, status, missing);
        },
        async fit(options) {
          const graph = graphRef.current;
          if (!graph) {
            return adapterResult(options, "failed", [], [], "그래프가 준비되지 않았습니다.");
          }
          const status = await runAnimation(options, (core, complete) => {
            if (options.reducedMotion || options.durationMs <= 0) {
              core.fit(core.elements(":visible"), 42);
              complete();
              return;
            }
            core.animate(
              { fit: { eles: core.elements(":visible"), padding: 42 } },
              {
                duration: options.durationMs,
                easing: options.easing,
                queue: false,
                complete,
              },
            );
          });
          return adapterResult(options, status);
        },
        async highlight(nodeIds, edgeIds, options) {
          const graph = graphRef.current;
          if (!graph) {
            return adapterResult(options, "failed", nodeIds, edgeIds);
          }
          const existingNodes = new Set(
            nodeIds.filter((id) => graph.getElementById(id).isNode()),
          );
          const existingEdges = new Set(
            edgeIds.filter((id) => graph.getElementById(id).isEdge()),
          );
          graph.batch(() => {
            graph.elements().removeClass("is-highlighted");
            for (const id of [...existingNodes, ...existingEdges]) {
              graph.getElementById(id).addClass("is-highlighted");
            }
          });
          onVisualChangeRef.current?.(options.commandId);
          return adapterResult(
            options,
            "completed",
            nodeIds.filter((id) => !existingNodes.has(id)),
            edgeIds.filter((id) => !existingEdges.has(id)),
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
          const keepNodes = new Set(nodeIds);
          const keepEdges = relatedEdgeIds(fixture, nodeIds, edgeIds);
          graph.batch(() => {
            graph.elements().removeClass("is-dimmed is-unrelated-hidden");
            if (enabled) {
              graph.nodes().forEach((node) => {
                if (!keepNodes.has(node.id())) {
                  node.addClass("is-dimmed");
                }
              });
              graph.edges().forEach((edge) => {
                if (!keepEdges.has(edge.id())) {
                  edge.addClass("is-dimmed");
                  if (hideUnrelatedEdges) {
                    edge.addClass("is-unrelated-hidden");
                  }
                }
              });
            }
          });
          onVisualChangeRef.current?.(options.commandId);
          return adapterResult(options);
        },
        async filterRelations(relationTypes, options) {
          const graph = graphRef.current;
          if (!graph) {
            return adapterResult(options, "failed");
          }
          const allowed = new Set(relationTypes);
          graph.batch(() => {
            graph.edges().forEach((edge) => {
              edge.toggleClass(
                "is-filtered",
                allowed.size > 0 && !allowed.has(String(edge.data("type"))),
              );
            });
          });
          onVisualChangeRef.current?.(options.commandId);
          return adapterResult(options);
        },
        async reset(options) {
          const graph = graphRef.current;
          if (!graph) {
            return adapterResult(options, "failed");
          }
          graph.elements().removeClass(
            "is-highlighted is-dimmed is-filtered is-unrelated-hidden",
          );
          onVisualChangeRef.current?.(options.commandId);
          const status = await runAnimation(options, (core, complete) => {
            if (options.reducedMotion || options.durationMs <= 0) {
              core.fit(core.elements(), 42);
              complete();
              return;
            }
            core.animate(
              { fit: { eles: core.elements(), padding: 42 } },
              {
                duration: options.durationMs,
                easing: options.easing,
                queue: false,
                complete,
              },
            );
          });
          return adapterResult(options, status);
        },
        cancel() {
          generationRef.current += 1;
          graphRef.current?.stop(true, false);
          settlePending();
        },
      }),
      [fixture],
    );

    return (
      <div
        ref={containerRef}
        className="graph-renderer"
        role="img"
        aria-label="AMS 기술 선택 의사결정 지식 그래프"
      />
    );
  },
);
