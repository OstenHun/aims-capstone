"use client";

import cytoscape, { type Core, type StylesheetJson, type CollectionReturnValue } from "cytoscape";
import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import { EXPLORER_NODE_COLORS, NODE_COLORS } from "../graph/colors";
import { DIAGRAM_THEME, diagramNodeLabel, diagramPosition } from "../graph/diagramStyle";
import { isMemberLibrary } from "../graph/presentation";
import type { Appearance, GraphFixture, GraphNodeData, MapStage, Selection, Viewport } from "../graph/types";

export type GraphControls = {
  getViewport(): Viewport | null;
  restore(viewport: Viewport): void;
  zoomBy(factor: number): void;
  fit(): void;
  focus(selection: Selection): void;
};
type Props = { accessibleName: string; fixture: GraphFixture; stage: MapStage; visibleIds: string[]; appearance: Appearance; selection: Selection | null; relations: string[]; citation: { targets: Selection[] } | null;
  questionTargets: Selection[]; initialIds?: string[]; onPreview(node: GraphNodeData | null): void;
  onSelect(selection: Selection | null): void; onViewport(viewport: Viewport): void; onReady(ready: boolean): void;
  /** The reader dragged, scrolled or pinched the map (not a programmatic move). */
  onUserMove?(): void };

const MOTION_MS = 260;
// Member maps: Aolda branches to departments and workspaces, a workspace to projects, a project to documents.
const memberTreeEdges = 'edge[type = "organizes"], edge[type = "workspace"]';
const memberProjectEdges = 'edge[type = "includes"]';
const memberDocumentEdges = 'edge[type = "contains"]';
// A development project: project to its six facets, facet to its points and both to the documents they cite.
const memberFacetEdges = 'edge[type = "facet"]';
const memberColumnEdges = 'edge[type = "point"], edge[type = "evidence"]';
const memberFoldedEdges = 'edge[type = "folded"]';
const branchHitPixels = 8;
const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// Every new camera intent replaces the previous one; direct manipulation calls stop().
function moveCamera(cy: Core, view: { zoom: number; pan: { x: number; y: number } }) {
  cy.stop(true, false);
  if (reducedMotion()) cy.viewport(view);
  else cy.animate(view, { duration: MOTION_MS, easing: "ease-out-cubic" });
}
function fitCamera(cy: Core, targets: CollectionReturnValue, padding: number, bottomSpace = 0) {
  if (targets.empty()) { cy.stop(true, false); return; }
  // Recompute bounds after display changes; cached hidden-node bounds can be empty.
  const boundsOptions = { includeLabels: true, useCache: false }; // Cytoscape 3.34 runtime option (omitted by bundled types).
  const bounds = targets.boundingBox(boundsOptions);
  const height = cy.height() - bottomSpace;
  const zoom = Math.max(cy.minZoom(), Math.min(cy.maxZoom(), 1.15,
    (cy.width() - padding * 2) / Math.max(bounds.w, 1), (height - padding * 2) / Math.max(bounds.h, 1)));
  moveCamera(cy, { zoom, pan: { x: cy.width() / 2 - (bounds.x1 + bounds.x2) / 2 * zoom,
    y: height / 2 - (bounds.y1 + bounds.y2) / 2 * zoom } });
}

// A long document list starts at its first rows instead of shrinking every title out of reach.
function fitInitial(cy: Core, ids?: string[]) {
  const visible = cy.elements(":visible");
  cy.fit(ids ? visible.filter(element => element.isNode() && ids.includes(element.id())) : visible, 72);
  if (cy.zoom() > 1.15) cy.zoom({ level: 1.15, renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 } });
}

function fitPadding(cy: Core, fixture: GraphFixture, padding: number): number {
  return isMemberLibrary(fixture) ? Math.min(padding, cy.width() * .07) : padding;
}

function styles(appearance: Appearance): StylesheetJson {
  const theme = DIAGRAM_THEME[appearance];
  return [
    { selector: "node", style: { width: 24, height: 24, "background-color": theme.canvas, "border-width": 1.5,
      "border-color": "data(color)", label: "data(diagramLabel)", color: theme.text, "font-family": "Noto Sans KR Variable, Noto Sans KR, system-ui, sans-serif",
      "font-size": 14, "font-weight": 500, "text-wrap": "wrap", "text-valign": "bottom", "text-margin-y": 12,
      "transition-property": "border-width, border-color, underlay-opacity, underlay-padding", "transition-duration": reducedMotion() ? 0 : MOTION_MS, "transition-timing-function": "ease-out-cubic",
      "text-background-color": theme.canvas, "text-background-opacity": .9, "text-background-padding": "3px" } },
    { selector: "edge", style: { "transition-property": "line-color, target-arrow-color, width, line-opacity", "transition-duration": reducedMotion() ? 0 : MOTION_MS, "transition-timing-function": "ease-out-cubic", width: 1.2, "curve-style": "bezier", "line-color": theme.arrow, "target-arrow-color": theme.arrow,
      "target-arrow-shape": "triangle", label: "data(label)", color: theme.muted, "font-size": 11,
      "text-background-color": theme.canvas, "text-background-opacity": .95, "text-background-padding": "4px", "text-margin-y": -10 } },
    { selector: ".related", style: { "border-color": theme.emphasis, "border-width": 3 } },
    { selector: "node.peripheral", style: { "background-opacity": .65, "border-opacity": .65 } },
    { selector: "edge.peripheral", style: { "line-opacity": .3 } },
    { selector: "node.selected", style: { "border-color": "data(color)", "border-width": 3, "outline-color": theme.emphasis, "outline-width": 1.5, "outline-offset": 5, "underlay-shape": "ellipse", "underlay-color": theme.emphasis, "underlay-opacity": .1, "underlay-padding": 8, color: theme.emphasis, "font-weight": 700 } },
    { selector: "edge.filtered", style: { display: "none" } },
    { selector: ".concealed", style: { display: "none" } },
    { selector: 'node[id ^= "view:"]', style: { width: 28, height: 28, "border-width": 1.3, "font-size": 14 } },
    { selector: 'node[id ^= "view:"][id !^= "view:facet:"]', style: { "text-halign": "right", "text-valign": "center", "text-margin-x": 9, "text-margin-y": 10 } },
    { selector: 'node[id = "view:aolda"]', style: { "text-halign": "center", "text-valign": "top", "text-margin-x": 0, "text-margin-y": -9 } },
    { selector: 'node[id = "project-ams"]', style: { "text-halign": "left", "text-valign": "center", "text-margin-x": -9, "text-margin-y": 0 } },
    { selector: 'node[id = "view:facet:technology"]', style: { "text-halign": "right", "text-valign": "center", "text-margin-x": 9, "text-margin-y": 0 } },
    { selector: 'node[kind = "rationale"]', style: { "text-valign": "top", "text-margin-y": -9 } },
    // Member project nodes (IDs "project:…") are the first thing a reader scans for.
    { selector: 'node[id ^= "project:"], node[id ^= "board:"], node[id ^= "dept:"]', style: { width: 28, height: 28, "font-size": 16, "font-weight": 600 } },
    { selector: 'node[id = "aims-notion-library"]', style: { width: 34, height: 34, "font-size": 18, "font-weight": 700 } },
    { selector: 'edge[type = "view"]', style: { "target-arrow-shape": "none", "line-color": "#b8d8ee", width: 1 } },
    { selector: "edge.related, edge.selected", style: { "line-color": theme.emphasis, "target-arrow-color": theme.emphasis, width: 3 } },
    { selector: "node.cited", style: { "border-color": theme.emphasis, "border-width": 6, "underlay-shape": "ellipse", "underlay-color": theme.emphasis, "underlay-opacity": .18, "underlay-padding": 9 } },
    { selector: "edge.cited", style: { "line-color": theme.emphasis, "target-arrow-color": theme.emphasis, width: 5 } },
    { selector: "edge.question-related", style: { "line-color": theme.emphasis, "target-arrow-color": theme.emphasis, width: 2 } },
    { selector: `${memberTreeEdges}, ${memberProjectEdges}, ${memberDocumentEdges}`,
      style: { label: "", "line-opacity": .48 } },
    { selector: memberTreeEdges, style: { "target-arrow-shape": "none", "curve-style": "taxi", "taxi-direction": "downward", "taxi-turn": "50%" } },
    // Turn above the target row. The left corridor remains clear of other rows' title boxes.
    { selector: memberDocumentEdges,
      style: { "curve-style": "taxi", "taxi-direction": "downward", "taxi-turn": "-42px" } },
    { selector: memberProjectEdges,
      style: { "curve-style": "taxi", "taxi-direction": "downward", "taxi-turn": "-36px", "target-arrow-shape": "none" } },
    { selector: `${memberTreeEdges}.related, ${memberProjectEdges}.related`, style: { "line-opacity": .9 } },
    { selector: `${memberProjectEdges}.selected, ${memberDocumentEdges}.cited, ${memberDocumentEdges}.selected`,
      style: { label: "data(label)", "line-opacity": 1, width: 3, "z-index": 1 } },
    // A development project's facets: items stacked in columns carry their labels to the right.
    { selector: 'node[place = "right"]', style: { "text-halign": "right", "text-valign": "center", "text-margin-x": 10, "text-margin-y": 0 } },
    { selector: 'node[place = "left"]', style: { "text-halign": "left", "text-valign": "center", "text-margin-x": -10, "text-margin-y": 0 } },
    { selector: 'node[kind = "facet"]', style: { width: 28, height: 28, "font-size": 15, "font-weight": 600 } },
    { selector: 'node[kind = "point"]', style: { width: 20, height: 20, "font-size": 13 } },
    { selector: 'node[id ^= "docs:"]', style: { shape: "round-rectangle", width: 30, height: 22 } },
    { selector: `${memberFacetEdges}, ${memberColumnEdges}, ${memberFoldedEdges}`,
      style: { label: "", "line-opacity": .48, "target-arrow-shape": "none" } },
    // One bus above the facet row, like the workspace's projects.
    { selector: memberFacetEdges, style: { "curve-style": "taxi", "taxi-direction": "downward", "taxi-turn": "-36px" } },
    // A rail down the left of a column turns into each item just above its row.
    { selector: memberColumnEdges, style: { "curve-style": "taxi", "taxi-direction": "downward", "taxi-turn": "-30px" } },
    { selector: memberFoldedEdges, style: { "line-style": "dashed" } },
    // A document shown under another facet is linked only while its item is chosen, so idle lines never cross the columns.
    { selector: "edge[?cross]", style: { opacity: 0, events: "no" } },
    { selector: "edge[?cross].related, edge[?cross].selected", style: { opacity: 1, events: "yes", "z-index": 2 } },
    { selector: 'edge[type = "facet"].related, edge[type = "point"].related, edge[type = "evidence"].related', style: { "line-opacity": .9 } },
    // The chosen item's lines say which numbered source they are, matching the [n] in its summary.
    { selector: 'edge[type = "evidence"].related, edge[type = "evidence"].selected', style: { label: "data(label)", "line-opacity": 1 } },
  ];
}

export const GraphCanvas = forwardRef<GraphControls, Props>(function GraphCanvas(props, ref) {
  const host = useRef<HTMLDivElement>(null);
  const graph = useRef<Core | null>(null);
  const callbacks = useRef(props);
  const previousVisible = useRef(new Set(props.visibleIds));
  const entrances = useRef(new Map<string, { x: number; y: number }>());
  useEffect(() => { callbacks.current = props; }, [props]);

  useEffect(() => {
    if (!host.current) return;
    const cy = cytoscape({ container: host.current, elements: [
      ...props.fixture.nodes.map((node, index) => ({ data: { ...node, diagramLabel: diagramNodeLabel(node.label, node.kind), color: EXPLORER_NODE_COLORS[node.kind] }, position: diagramPosition(node, index) })),
      ...props.fixture.edges.map(edge => ({ data: edge })),
    ], style: styles("light"), layout: { name: "preset" }, minZoom: .2, maxZoom: 2.5, wheelSensitivity: .2,
    autoungrabify: true, autounselectify: true, boxSelectionEnabled: false });
    const visible = new Set(callbacks.current.visibleIds);
    cy.nodes().forEach(node => { node.toggleClass("concealed", !visible.has(node.id())); });
    cy.edges().forEach(edge => { edge.toggleClass("concealed", !visible.has(edge.source().id()) || !visible.has(edge.target().id())); });
    graph.current = cy;
    previousVisible.current = visible;
    entrances.current.clear();
    const interrupt = () => cy.stop(true, false);
    const container = host.current;
    container.addEventListener("pointerdown", interrupt, true);
    container.addEventListener("wheel", interrupt, { capture: true, passive: true });
    const preference = window.matchMedia("(prefers-reduced-motion: reduce)");
    const updateMotion = () => {
      interrupt();
      for (const [id, position] of entrances.current) cy.getElementById(id).stop(true, false).position(position).removeStyle("opacity");
      entrances.current.clear();
      cy.style(styles(callbacks.current.appearance));
    };
    preference.addEventListener("change", updateMotion);
    const report = () => { const pan = cy.pan(); callbacks.current.onViewport({ zoom: cy.zoom(), x: pan.x, y: pan.y }); };
    cy.on("tap", "node, edge", event => {
      const target = event.target;
      if (target.is(memberDocumentEdges)) {
        const turn = target.segmentPoints()?.at(-1);
        // The rail can represent several documents. Only the last drop identifies a specific edge.
        if (!turn || event.position.y <= turn.y || Math.abs(event.position.x - turn.x) * cy.zoom() > branchHitPixels) {
          callbacks.current.onSelect({ kind: "node", id: target.source().id() });
          return;
        }
      }
      callbacks.current.onSelect({ kind: target.isNode() ? "node" : "edge", id: target.id() });
    });
    cy.on("tap", event => { if (event.target === cy) callbacks.current.onSelect(null); });
    cy.on("mouseover", "node", event => callbacks.current.onPreview(props.fixture.nodes.find(node => node.id === event.target.id()) ?? null));
    cy.on("mouseout", "node", () => callbacks.current.onPreview(null));
    cy.on("pan zoom", report);
    cy.on("dragpan scrollzoom pinchzoom", () => callbacks.current.onUserMove?.());
    const resize = new ResizeObserver(() => cy.resize());
    resize.observe(host.current);
    fitInitial(cy, callbacks.current.initialIds);
    report();
    callbacks.current.onReady(true);
    return () => { container.removeEventListener("pointerdown", interrupt, true); container.removeEventListener("wheel", interrupt, true); preference.removeEventListener("change", updateMotion); resize.disconnect(); graph.current = null; cy.destroy(); };
  }, [props.fixture]);

  useEffect(() => {
    const cy = graph.current;
    if (!cy) return;
    const visible = new Set(props.visibleIds);
    for (const [id, position] of entrances.current) cy.getElementById(id).stop(true, false).position(position).removeStyle("opacity");
    entrances.current.clear();
    cy.batch(() => {
      cy.nodes().forEach(node => { node.toggleClass("concealed", !visible.has(node.id())); });
      cy.edges().forEach(edge => { edge.toggleClass("concealed", !visible.has(edge.source().id()) || !visible.has(edge.target().id())); });
    });
    // Public style getters flush lazy class changes before :visible and bounds queries.
    cy.elements().forEach(element => { element.style("display"); });
    if (!reducedMotion()) {
      cy.nodes().filter(node => visible.has(node.id()) && !previousVisible.current.has(node.id())).forEach(node => {
        const destination = { ...node.position() };
        entrances.current.set(node.id(), destination);
        node.position({ x: destination.x, y: destination.y - 18 }).style("opacity", .001);
        node.animate({ position: destination, style: { opacity: 1 } }, { duration: MOTION_MS, easing: "ease-out-cubic", complete: () => {
          if (entrances.current.get(node.id()) === destination) { entrances.current.delete(node.id()); node.removeStyle("opacity"); }
        } });
      });
    }
    previousVisible.current = visible;
  }, [props.visibleIds]);

  useEffect(() => { graph.current?.stop(true, false); }, [props.selection, props.relations]);

  useEffect(() => {
    const cy = graph.current;
    if (!cy) return;
    const initial = callbacks.current.initialIds;
    if (initial) { fitCamera(cy, cy.nodes(":visible").filter(node => initial.includes(node.id())), fitPadding(cy, callbacks.current.fixture, 48), 32); return; }
    const nodes = props.stage === "overview" ? cy.nodes(":visible") : cy.nodes(":visible").filter(node => !node.id().startsWith("view:") || node.id().startsWith("view:facet:"));
    const ids = new Set(nodes.map(node => node.id()));
    const targets = nodes.union(cy.edges(":visible").filter(edge => ids.has(edge.source().id()) && ids.has(edge.target().id())));
    fitCamera(cy, targets, fitPadding(cy, callbacks.current.fixture, 48), 32);
  }, [props.stage]);

  useEffect(() => {
    const cy = graph.current;
    if (!cy) return;
    const colors = props.appearance === "light" ? EXPLORER_NODE_COLORS : NODE_COLORS;
    cy.batch(() => { for (const node of props.fixture.nodes) cy.getElementById(node.id).data({ color: colors[node.kind] }); });
    // Update style in place: theme changes must not recreate the renderer or fit the map.
    cy.style(styles(props.appearance));
  }, [props.appearance, props.fixture]);

  useEffect(() => {
    const cy = graph.current;
    if (!cy) return;
    cy.batch(() => {
      cy.elements().removeClass("selected related peripheral");
      cy.edges().forEach(edge => { edge.toggleClass("filtered", edge.data("type") !== "view" && !props.relations.includes(edge.data("type"))); });
      const facet = cy.getElementById(`view:facet:${props.stage}`);
      const selected = props.selection ? cy.getElementById(props.selection.id).union(facet) : facet;
      if (selected.empty()) return;
      selected.addClass("selected");
      const seed = props.selection?.id === "project-ams" && !facet.empty() ? facet : selected;
      // Not ":visible": an idle evidence line drawn transparent (edge[?cross]) still belongs to the chosen item.
      const incident = seed.nodes().connectedEdges().not(".concealed, .filtered").union(seed.edges());
      const neighborhood = seed.union(incident).union(incident.connectedNodes(":visible"));
      neighborhood.not(selected).addClass("related");
      // Navigation branches remain quiet; emphasize only the currently open facet path.
      cy.edges('[type = "view"]').removeClass("related");
      if (!facet.empty()) facet.connectedEdges().filter(":visible").addClass("related");
      cy.elements(":visible").not(neighborhood).addClass("peripheral");
    });
  }, [props.selection, props.relations, props.fixture, props.stage, props.visibleIds]);

  useEffect(() => {
    const cy = graph.current;
    if (!cy) return;
    cy.elements().removeClass("cited");
    if (!props.citation) return;
    const ids = new Set(props.citation.targets.map(target => target.id));
    const targets = cy.elements().filter(element => ids.has(element.id()));
    targets.addClass("cited");
    // A member document hangs from a long branch; framing the branch would shrink every title.
    const area = isMemberLibrary(props.fixture) && targets.nodes().nonempty() ? targets.filter(element => element.isNode()) : targets.union(targets.connectedNodes());
    const boundsOptions = { includeLabels: true, useCache: false };
    const bounds = area.renderedBoundingBox(boundsOptions);
    // Already readable evidence needs emphasis. Otherwise reveal only the clipped margin.
    const padding = fitPadding(cy, props.fixture, 48);
    if (bounds.w > cy.width() - padding * 2 || bounds.h > cy.height() - padding * 2) fitCamera(cy, area, padding);
    else {
      const dx = bounds.x1 < padding ? padding - bounds.x1 : Math.min(0, cy.width() - padding - bounds.x2);
      const dy = bounds.y1 < padding ? padding - bounds.y1 : Math.min(0, cy.height() - padding - bounds.y2);
      if (dx || dy) { const pan = cy.pan(); moveCamera(cy, { zoom: cy.zoom(), pan: { x: pan.x + dx, y: pan.y + dy } }); }
      else cy.stop(true, false);
    }
    host.current?.focus({ preventScroll: true });
    host.current?.scrollIntoView({ block: "nearest", behavior: "instant" });
    return () => { if (!cy.destroyed()) cy.stop(true, false); };
  }, [props.citation, props.fixture]);

  useEffect(() => {
    const cy = graph.current;
    if (!cy) return;
    cy.elements().removeClass("question-related");
    if (!props.questionTargets.length) return;
    const ids = new Set(props.questionTargets.map(target => target.id));
    const targets = cy.elements().filter(element => ids.has(element.id()));
    targets.addClass("question-related");
    fitCamera(cy, targets.union(targets.connectedNodes()), 80);
    return () => { if (!cy.destroyed()) cy.stop(true, false); };
  }, [props.questionTargets, props.fixture]);

  useImperativeHandle(ref, () => ({
    getViewport: () => { const cy = graph.current; if (!cy) return null; const pan = cy.pan(); return { zoom: cy.zoom(), x: pan.x, y: pan.y }; },
    restore: view => { graph.current?.stop(true, false).viewport({ zoom: view.zoom, pan: { x: view.x, y: view.y } }); },
    zoomBy: factor => { const cy = graph.current; if (cy) { cy.stop(true, false); cy.zoom({ level: cy.zoom() * factor, renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 } }); } },
    fit: () => { const cy = graph.current; if (cy) { fitCamera(cy, cy.elements(":visible"), fitPadding(cy, callbacks.current.fixture, 88)); } },
    focus: selection => { const cy = graph.current; if (!cy) return; const target = cy.getElementById(selection.id); if (target.empty() || !target.visible()) return; const center = selection.kind === "node" ? target.position() : target.midpoint();
      const pan = { x: cy.width() / 2 - center.x * 1.15, y: cy.height() / 2 - center.y * 1.15 };
      moveCamera(cy, { zoom: 1.15, pan }); },
  }), []);

  return <div className="graph-canvas" ref={host} role="group" tabIndex={0} aria-label={props.accessibleName} aria-describedby="graph-help" onKeyDown={event => {
    const cy = graph.current;
    if (!cy) return;
    const pan: Record<string, { x: number; y: number }> = { ArrowLeft: { x: 40, y: 0 }, ArrowRight: { x: -40, y: 0 }, ArrowUp: { x: 0, y: 40 }, ArrowDown: { x: 0, y: -40 } };
    cy.stop(true, false);
    if (pan[event.key]) { event.preventDefault(); callbacks.current.onUserMove?.(); cy.panBy(pan[event.key]); }
    if (event.key === "Escape") callbacks.current.onSelect(null);
  }} />;
});
