import type { GraphFixture } from "@/graph/types";

export type Selection = { kind: "node" | "edge"; id: string };
export type EvidenceRef = { source_id: string; excerpt_id: string; source_version?: string };

export function evidenceLabel(kind: string | undefined, element: "node" | "edge") {
  if (element === "node") return "원문 발췌 연결";
  if (kind === "curated_topic_index") return "편집자가 연결한 주제 색인 (원문 명시 관계 아님)";
  if (kind === "inferred") return "추론 관계";
  if (kind === "explicit" || kind === "explicit_source_statement") return "원문 명시 관계";
  return "관계 근거 유형 미확인";
}

export function visibleEdges(graph: GraphFixture, relations: string[], focusedIds: string[] | null = null) {
  const types = new Set(relations);
  return graph.edges.filter(edge => types.has(edge.type) && (!focusedIds || focusedIds.includes(edge.id)));
}

export function selectionTargets(graph: GraphFixture, selection: Selection) {
  if (selection.kind === "node") return graph.nodes.some(n => n.id === selection.id)
    ? { nodes: [selection.id], edges: [] } : null;
  const edge = graph.edges.find(e => e.id === selection.id);
  return edge ? { nodes: [edge.source, edge.target], edges: [edge.id] } : null;
}

export function graphSearchMatches(graph: GraphFixture, query: string) {
  const normalized = query.trim().toLocaleLowerCase("ko");
  if (!normalized) return { nodes: graph.nodes, edges: graph.edges };
  const nodeById = new Map(graph.nodes.map(node => [node.id, node]));
  const includes = (...values: (string | undefined)[]) => values.some(value => value?.toLocaleLowerCase("ko").includes(normalized));
  return {
    nodes: graph.nodes.filter(node => includes(node.label, node.summary, node.kind, node.id)),
    edges: graph.edges.filter(edge => includes(
      edge.label,
      edge.type,
      edge.id,
      nodeById.get(edge.source)?.label,
      nodeById.get(edge.target)?.label,
    )),
  };
}

export function relationDisplay(graph: GraphFixture, type: string) {
  const labels = [...new Set(graph.edges.filter(edge => edge.type === type).map(edge => edge.label))];
  return { label: labels[0] ?? "관계 설명 없음", count: graph.edges.filter(edge => edge.type === type).length };
}

export function isMatchingEvidence(ref: EvidenceRef, evidence: { source_id: string; excerpt_id: string; source_version?: string; graph_generation: string; dataset_id: string }, dataset: { dataset_id: string; graph_generation: string }) {
  return evidence.dataset_id === dataset.dataset_id && evidence.graph_generation === dataset.graph_generation
    && evidence.source_id === ref.source_id && evidence.excerpt_id === ref.excerpt_id
    && (!ref.source_version || evidence.source_version === ref.source_version);
}
