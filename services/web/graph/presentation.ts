import type { GraphFixture, GraphNodeData, MapStage } from "./types";

// Presentation-only navigation. These IDs never enter the server snapshot or graph_context.
export const facets = [
  ["background", "배경과 목표"], ["technology", "기술과 선택 이유"],
  ["architecture", "구조와 주요 기능"], ["operations", "현재 상태와 운영"],
  ["outcomes", "결과와 배운 점"], ["direction", "앞으로의 방향"],
] as const;
export const organization = [
  ["aolda", "Aolda", 500, 80], ["dev", "개발팀", 100, 210],
  ["infra", "인프라팀", 300, 210], ["ops", "운영지원팀", 500, 210],
  ["exec", "임원진", 700, 210], ["design", "디자인팀", 900, 210],
  ["projects", "프로젝트 보드", 100, 350], ["issues", "인프라 이슈", 300, 350],
  ["opsmeet", "운영지원팀 회의", 500, 350], ["execmeet", "임원진 회의", 700, 350],
  ["designboard", "디자인 보드", 900, 350],
] as const;
const positions: Record<string, [number, number]> = {
  "project-ams": [100, 510], "decision-metrics-retention": [280, 850],
  "technology-thanos": [530, 910], "rationale-long-term-retention": [820, 850],
  "document-ams-final-report": [660, 1070], "market-research": [100, 1120],
  cytoscape: [100, 1270], rag: [860, 1130], opensearch: [860, 1280],
};
export const memberLibrary = "aims-notion-library";
// Organization tree from the design: Aolda, a row of departments, each department's workspaces below.
const organizationColumnGap = 210;
const departmentRow = 120;
const boardRow = 240;
const boardRowGap = 104;
// An opened workspace lists its projects in rows under the tree.
const projectColumns = 4;
const projectColumnGap = 220;
const projectRowGap = 128;
// An opened project hangs below its workspace; documents fill rows to its right.
const memberDocumentColumns = 4;
const memberDocumentGutter = 120;
const memberDocumentColumnGap = 185;
const memberDocumentRowGap = 118;

export function isMemberLibrary(graph: GraphFixture): boolean {
  return graph.nodes.some(node => node.id === memberLibrary && node.kind === "topic");
}

/** The project whose documents or facets this member snapshot shows, if exactly one is open. */
export function openMemberProject(graph: GraphFixture): GraphNodeData | undefined {
  if (!isMemberLibrary(graph) || !graph.nodes.some(node => node.kind === "document" || node.kind === "facet")) return undefined;
  const projects = graph.nodes.filter(node => node.kind === "project");
  return projects.length === 1 ? projects[0] : undefined;
}

/** How an open development project is shown: its six facets with the document list folded into one
 * node ("facets"), or the facets above the unfolded list ("documents"). Undefined for other projects. */
export function memberFacetMode(graph: GraphFixture): { mode: "facets" | "documents"; folded?: GraphNodeData } | undefined {
  if (!isMemberLibrary(graph) || !graph.nodes.some(node => node.kind === "facet")) return undefined;
  const folded = graph.nodes.find(node => node.id.startsWith("docs:"));
  return folded ? { mode: "facets", folded } : { mode: "documents" };
}

/** The workspace whose projects this member snapshot lists, if one is open without documents. */
export function openMemberBoard(graph: GraphFixture): GraphNodeData | undefined {
  if (!isMemberLibrary(graph) || graph.nodes.some(node => node.kind === "document" || node.kind === "facet")) return undefined;
  const source = graph.edges.find(edge => edge.type === "includes")?.source;
  return graph.nodes.find(node => node.id === source);
}

/** Labels from Aolda down to the given node, following the tree's edges upward. */
export function memberPath(graph: GraphFixture, id: string): string[] {
  const labels: string[] = [];
  for (let current: string | undefined = id; current; current = graph.edges.find(edge => edge.target === current && edge.type !== "contains")?.source) {
    const node = graph.nodes.find(item => item.id === current);
    if (!node || labels.length > 5) break;
    labels.unshift(node.label);
  }
  return labels;
}

function memberPresentation(snapshot: GraphFixture): GraphFixture {
  // Cytoscape positions multiply x by 1.5 (diagramPosition); divide here to keep pixel gaps.
  const at = (x: number, y: number) => ({ x: x / 1.5, y });
  const departments = snapshot.nodes.filter(node => node.id.startsWith("dept:"));
  const column = new Map(departments.map((node, i) => [node.id, i]));
  const boardColumn = new Map<string, number>();
  const boardDepth = new Map<string, number>();
  for (const edge of snapshot.edges.filter(item => item.type === "workspace")) {
    const i = column.get(edge.source) ?? 0;
    const depth = [...boardColumn.values()].filter(value => value === i).length;
    boardColumn.set(edge.target, i); boardDepth.set(edge.target, depth);
  }
  const boardsBottom = boardRow + Math.max(0, ...boardDepth.values()) * boardRowGap;
  const documents = snapshot.nodes.filter(node => node.kind === "document");
  const projects = snapshot.nodes.filter(node => node.kind === "project");
  const facetNodes = snapshot.nodes.filter(node => node.kind === "facet");
  const parentOf = new Map(snapshot.edges.filter(edge => edge.type === "includes").map(edge => [edge.target, edge.source]));
  const singleProject = (documents.length > 0 || facetNodes.length > 0) && projects.length === 1;
  let projectIndex = 0;
  let documentIndex = 0;
  const projectTop = boardsBottom + 150;
  const projectRows = singleProject ? 1 : Math.ceil(projects.length / projectColumns);
  const firstProjectX = singleProject ? (boardColumn.get(parentOf.get(projects[0].id) ?? "") ?? 0) * organizationColumnGap : 0;
  const facetTop = projectTop + facetRowTop;
  const tree = facetNodes.length ? facetTree(snapshot, firstProjectX + memberDocumentGutter, facetTop) : undefined;
  // An opened project keeps its documents right below it (below its facets when it has them).
  const documentTop = tree ? tree.bottom + facetRowTop - 10
    : projectTop + (singleProject ? memberDocumentRowGap - 6 : projectRows * projectRowGap) + 8;
  const nodes = snapshot.nodes.map(node => {
    const placed = tree?.positions.get(node.id);
    if (placed) return { ...node, ...at(placed.x, placed.y), place: "right" as const };
    if (node.id.startsWith("docs:")) return { ...node, ...at(firstProjectX + facetColumnGap, projectTop), place: "right" as const };
    if (node.id === memberLibrary) return { ...node, ...at((departments.length - 1) * organizationColumnGap / 2, 0) };
    if (column.has(node.id)) return { ...node, ...at(column.get(node.id)! * organizationColumnGap, departmentRow) };
    if (boardColumn.has(node.id)) return { ...node, ...at(boardColumn.get(node.id)! * organizationColumnGap, boardRow + boardDepth.get(node.id)! * boardRowGap) };
    if (node.kind === "project") {
      // Lines to the facets leave the project downward; its name goes to the empty left side instead.
      if (singleProject) return { ...node, ...at(firstProjectX, projectTop), ...(tree ? { place: "left" as const } : {}) };
      const i = projectIndex++;
      return { ...node, ...at((i % projectColumns) * projectColumnGap, projectTop + Math.floor(i / projectColumns) * projectRowGap) };
    }
    if (node.kind !== "document") return node;
    const i = documentIndex++;
    // Short titles such as "0315 회의" repeat across a project; the record date tells them apart.
    // The summary is "project · date · status — preview"; take the date field, never a date in the text.
    const date = node.summary.split(" — ")[0].split(" · ").find(part => /^\d{4}-\d{2}-\d{2}$/.test(part));
    const label = date && Array.from(node.label).length <= 12 && !node.label.includes(date.slice(5)) ? `${node.label} · ${date}` : node.label;
    const x = (singleProject ? firstProjectX : 0) + memberDocumentGutter + (i % memberDocumentColumns) * memberDocumentColumnGap;
    return { ...node, label, ...at(x, documentTop + Math.floor(i / memberDocumentColumns) * memberDocumentRowGap) };
  });
  // Lines from a workspace to a grid of projects would cross other projects and read as a chain;
  // the grid directly below the selected workspace already shows where the projects belong.
  const edges = (singleProject ? snapshot.edges : snapshot.edges.filter(edge => edge.type !== "includes"))
    // Within a column every line runs down that column's rails; only a line to another column waits to be chosen.
    .map(edge => edge.type === "evidence" && tree && tree.column.get(edge.target) !== tree.column.get(edge.source) ? { ...edge, cross: true } : edge);
  return { nodes, edges };
}

// A development project's six facets sit in fixed columns. Under each facet hang its points, each point's
// documents right below it, then the documents only the facet itself cites: an indented tree, so every
// line runs down a clear rail left of its items and turns into them, never through another item or label.
const facetsPerRow = 3;
const facetColumnGap = 300;
const facetIndent = 44;
const facetRowGap = 76;
const facetRowBreak = 40; // extra room above the second row, where the project's line turns in
const facetRowTop = 140;

function facetTree(snapshot: GraphFixture, left: number, top: number) {
  const positions = new Map<string, { x: number; y: number }>();
  const column = new Map<string, number>(); // facet, point or document -> the facet column it stands in
  const number = (label: string) => Number(label.replace(/\D/g, "")) || 0;
  const cited = (source: string) => snapshot.edges.filter(edge => edge.type === "evidence" && edge.source === source)
    .sort((a, b) => number(a.label) - number(b.label)).map(edge => edge.target);
  // Three facets to a row keep the map readable at the panel's width; the second row starts below the
  // tallest tree of the first, and the project's line to it runs down the empty lane left of both rows.
  let rowTop = top;
  let bottom = top;
  snapshot.nodes.filter(node => node.kind === "facet").forEach((facet, index) => {
    if (index % facetsPerRow === 0 && index > 0) rowTop = bottom + facetRowGap + facetRowBreak;
    const x = left + (index % facetsPerRow) * facetColumnGap;
    positions.set(facet.id, { x, y: rowTop }); column.set(facet.id, index);
    let y = rowTop + facetRowGap;
    const hang = (id: string, depth: number) => {
      if (positions.has(id)) return;
      positions.set(id, { x: x + depth * facetIndent, y }); column.set(id, index); y += facetRowGap;
    };
    const points = snapshot.edges.filter(edge => edge.type === "point" && edge.source === facet.id).map(edge => edge.target);
    for (const point of points) {
      hang(point, 1);
      for (const document of cited(point)) hang(document, 2);
    }
    for (const document of cited(facet.id)) hang(document, 1);
    bottom = Math.max(bottom, y - facetRowGap);
  });
  return { positions, column, bottom };
}

/** What the first camera position frames for an open development project: the project and the first row
 * of facets with their points, at a readable size. The second row is a scroll away. */
function facetFrame(graph: GraphFixture): string[] | undefined {
  const facetMode = memberFacetMode(graph);
  if (facetMode?.mode !== "facets") return undefined;
  const project = openMemberProject(graph);
  const firstRow = graph.nodes.filter(node => node.kind === "facet").slice(0, facetsPerRow).map(node => node.id);
  const points = graph.edges.filter(edge => edge.type === "point" && firstRow.includes(edge.source)).map(edge => edge.target);
  return [...(project ? [project.id] : []), ...(facetMode.folded ? [facetMode.folded.id] : []), ...firstRow, ...points];
}

/** Nodes that the first camera position should show for a long member view. */
export function memberInitialView(graph: GraphFixture, focus?: string): string[] | undefined {
  // A document opened from a citation or search starts centred on that document.
  if (focus && graph.nodes.some(node => node.id === focus && node.kind === "document")) return [focus];
  const openBoard = openMemberBoard(graph);
  // A workspace starts at its first two rows of projects; the rest are a scroll away.
  if (openBoard) return [openBoard.id, ...graph.nodes.filter(node => node.kind === "project").slice(0, projectColumns * 2).map(node => node.id)];
  const facets = facetFrame(graph);
  if (facets) return facets;
  const project = openMemberProject(graph);
  if (!project) return undefined;
  const documents = graph.nodes.filter(node => node.kind === "document");
  if (documents.length <= memberDocumentColumns * 2) return undefined;
  const board = graph.edges.find(edge => edge.type === "includes" && edge.target === project.id)?.source;
  return [...(board ? [board] : []), project.id, ...documents.slice(0, memberDocumentColumns * 2).map(node => node.id)];
}

export function presentationGraph(snapshot: GraphFixture, technologyRootId = "decision-metrics-retention", technologySummary = "Thanos 합성 근거 펼치기"): GraphFixture {
  if (isMemberLibrary(snapshot)) return memberPresentation(snapshot);
  const organizationNodes: GraphNodeData[] = organization.map(([id, label, x, y]) => ({
    id: `view:${id}`, label, kind: "topic", summary: "조직 탐색 안내 · 화면용 구조, 실제 조직 자료는 미연결", x: x / 1.5, y,
  }));
  const facetNodes: GraphNodeData[] = facets.map(([id, label], i) => ({
    id: `view:facet:${id}`, label, kind: "topic", summary: id === "technology" ? technologySummary : "이번 구현 범위 미연결", x: (100 + i * 170) / 1.5, y: 730,
  }));
  const links = [
    ...["dev", "infra", "ops", "exec", "design"].map(id => ["view:aolda", `view:${id}`]),
    ...[["dev", "projects"], ["infra", "issues"], ["ops", "opsmeet"], ["exec", "execmeet"], ["design", "designboard"]].map(([a, b]) => [`view:${a}`, `view:${b}`]),
    ["view:projects", "project-ams"], ...facetNodes.map(node => ["project-ams", node.id]),
    ["view:facet:technology", technologyRootId],
  ];
  // Bounded record rows below the technology facet; organization/project anchors stay fixed.
  // Only connected records are placed; no global simulation or anchor movement.
  const connected = new Set([technologyRootId]);
  for (let pass = 0; pass < snapshot.nodes.length; pass++) {
    for (const edge of snapshot.edges) {
      if (connected.has(edge.source) && edge.target !== "project-ams") connected.add(edge.target);
      if (connected.has(edge.target) && edge.source !== "project-ams") connected.add(edge.source);
    }
  }
  const records = snapshot.nodes.filter(node => node.id !== "project-ams" && connected.has(node.id));
  const local = new Map(records.map((node, index) => {
    const row = Math.floor(index / 3);
    // Offset the first record from the facet so their connecting edge remains visible.
    const point = { x: (node.id === technologyRootId ? 350 : 270 + (index % 3) * 280) / 1.5, y: 960 + row * 230 };
    return [node.id, point];
  }));
  return {
    nodes: [...organizationNodes, ...snapshot.nodes.map(node => {
      const placed = local.get(node.id);
      if (placed) return { ...node, ...placed };
      const point = positions[node.id];
      return point ? { ...node, x: point[0] / 1.5, y: point[1] } : node;
    }), ...facetNodes],
    edges: [...snapshot.edges, ...links.map(([source, target], i) => ({ id: `view:link:${i}`, source, target, type: "view", label: "" }))],
  };
}
export function visibleNodeIds(graph: GraphFixture, stage: MapStage, revealed: string[], technology = ["decision-metrics-retention", "technology-thanos", "rationale-long-term-retention", "document-ams-final-report"]): string[] {
  // The server already bounds a member view to one level: projects, or one project's documents.
  if (isMemberLibrary(graph)) return graph.nodes.map(node => node.id);
  return graph.nodes.filter(node => node.id.startsWith("view:facet:") ? stage !== "overview" :
    node.id.startsWith("view:") || node.id === "project-ams" || (stage === "technology" && technology.includes(node.id)) || revealed.includes(node.id)).map(node => node.id);
}
