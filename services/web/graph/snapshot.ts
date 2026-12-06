import { identifier, requireValid, type Answer, type Citation } from "../lib/protocol";
import type { GraphFixture, Selection } from "./types";

export type GraphContext = Selection & { dataset_id: string; generation: string };
export type GraphSnapshot = GraphFixture & {
  protocol_version: "aims.graph.synthetic.v0"; dataset_id: string; generation: string;
  bindings: { citation: Citation; targets: Selection[] }[];
  example_question: string; context_question: string;
};

function record(value: unknown, keys: string[]): Record<string, unknown> {
  requireValid(value !== null && typeof value === "object" && !Array.isArray(value));
  const object = value as Record<string, unknown>;
  requireValid(Object.keys(object).length === keys.length && keys.every(key => Object.hasOwn(object, key)));
  return object;
}
function list(value: unknown, max: number): unknown[] {
  requireValid(Array.isArray(value) && value.length <= max);
  return value;
}
function text(value: unknown, max: number) { requireValid(typeof value === "string" && Array.from(value).length > 0 && Array.from(value).length <= max); }
function integer(value: unknown, min: number, max: number) { requireValid(Number.isSafeInteger(value) && (value as number) >= min && (value as number) <= max); }

export function parseSnapshot(value: unknown, { facetEvidence = false } = {}): GraphSnapshot {
  const graph = record(value, ["protocol_version", "dataset_id", "generation", "nodes", "edges", "bindings", "example_question", "context_question"]);
  requireValid(graph.protocol_version === "aims.graph.synthetic.v0");
  identifier(graph.dataset_id); identifier(graph.generation);
  text(graph.example_question, 1000); text(graph.context_question, 1000);
  const nodes = new Set<string>();
  const edges = new Set<string>();
  for (const item of list(graph.nodes, 100)) {
    const node = record(item, ["id", "label", "kind", "summary", "x", "y"]);
    identifier(node.id); requireValid(!nodes.has(node.id)); nodes.add(node.id);
    text(node.label, 100); text(node.summary, 300);
    requireValid(["project", "decision", "rationale", "document", "technology", "topic", "facet", "point"].includes(node.kind as string));
    integer(node.x, -10000, 10000); integer(node.y, -10000, 10000);
  }
  requireValid(nodes.size > 0);
  for (const item of list(graph.edges, 200)) {
    const edge = record(item, ["id", "source", "target", "type", "label"]);
    identifier(edge.id); identifier(edge.source); identifier(edge.target); identifier(edge.type); text(edge.label, 100);
    requireValid(!nodes.has(edge.id) && !edges.has(edge.id) && nodes.has(edge.source) && nodes.has(edge.target)); edges.add(edge.id);
  }
  const evidence = new Set<string>();
  // Facet locators refer to absolute Notion block offsets, including later chunks.
  const locatorLimit = facetEvidence ? Number.MAX_SAFE_INTEGER : 4000;
  for (const item of list(graph.bindings, 100)) {
    const binding = record(item, ["citation", "targets"]);
    const citation = record(binding.citation, ["evidence_id", "source_id", "source_version", "locator"]);
    identifier(citation.evidence_id); identifier(citation.source_id); identifier(citation.source_version);
    requireValid(!evidence.has(citation.evidence_id)); evidence.add(citation.evidence_id);
    const locator = record(citation.locator, ["block_id", "start", "end"]);
    identifier(locator.block_id); integer(locator.start, 0, locatorLimit - 1); integer(locator.end, (locator.start as number) + 1, locatorLimit);
    const targets = new Set<string>();
    for (const item of list(binding.targets, 20)) {
      const target = record(item, ["kind", "id"]); identifier(target.id);
      requireValid(target.kind === "node" || target.kind === "edge");
      requireValid((target.kind === "node" ? nodes : edges).has(target.id) && !targets.has(target.id)); targets.add(target.id);
    }
    requireValid(targets.size > 0);
  }
  return value as GraphSnapshot;
}

export function citationTargets(snapshot: GraphSnapshot | undefined, answer: Answer | undefined, citation: Citation): Selection[] {
  if (!snapshot || !answer || snapshot.generation !== answer.generation) return [];
  const match = snapshot.bindings.find(({ citation: bound }) => bound.evidence_id === citation.evidence_id
    && bound.source_id === citation.source_id && bound.source_version === citation.source_version
    && bound.locator.block_id === citation.locator.block_id && bound.locator.start === citation.locator.start && bound.locator.end === citation.locator.end);
  return match?.targets ?? [];
}

/** Unknown citations may support a document-only answer. A known graph citation
 * must match exactly; a selected-context answer must stay on that selection. */
export function answerMatchesSnapshot(snapshot: GraphSnapshot, answer: Answer, context?: GraphContext): boolean {
  if (snapshot.generation !== answer.generation) return false;
  if (context && (context.dataset_id !== snapshot.dataset_id || context.generation !== snapshot.generation)) return false;
  return answer.citations.every(citation => {
    const targets = citationTargets(snapshot, answer, citation);
    if (context) return targets.some(target => target.kind === context.kind && target.id === context.id);
    return !snapshot.bindings.some(binding => binding.citation.evidence_id === citation.evidence_id) || targets.length > 0;
  });
}
