import type { GraphFixture, Selection } from "./types";

export function searchGraph(graph: GraphFixture, query: string, relations: string[]) {
  const term = query.trim().toLocaleLowerCase();
  const nodes = graph.nodes.filter(node => `${node.label} ${node.summary}`.toLocaleLowerCase().includes(term));
  const byId = new Map(graph.nodes.map(node => [node.id, node.label]));
  const edges = graph.edges.filter(edge => relations.includes(edge.type) &&
    `${edge.label} ${edge.type} ${byId.get(edge.source)} ${byId.get(edge.target)}`.toLocaleLowerCase().includes(term));
  return { nodes, edges };
}

export function visibleSelection(graph: GraphFixture, selection: Selection | null, relations: string[]): Selection | null {
  if (!selection) return null;
  const exists = selection.kind === "node" ? graph.nodes.some(node => node.id === selection.id) :
    graph.edges.some(edge => edge.id === selection.id && relations.includes(edge.type));
  return exists ? selection : null;
}
