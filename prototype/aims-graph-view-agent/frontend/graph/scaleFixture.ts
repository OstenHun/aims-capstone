import type { GraphFixture, NodeKind } from "@/graph/types";

export const SCALE_TIERS = [
  { id: "small", label: "300 nodes / 900 edges", nodes: 300, edges: 900 },
  {
    id: "medium",
    label: "1,000 nodes / 3,000 edges",
    nodes: 1_000,
    edges: 3_000,
  },
  {
    id: "large",
    label: "5,000 nodes / 15,000 edges",
    nodes: 5_000,
    edges: 15_000,
  },
] as const;

export type ScaleTierId = (typeof SCALE_TIERS)[number]["id"];

const NODE_KINDS: NodeKind[] = [
  "project",
  "decision",
  "technology",
  "rationale",
  "document",
  "topic",
];

const RELATIONS = [
  "HAS_DECISION",
  "SELECTED_TECHNOLOGY",
  "EXPLAINED_BY",
  "DOCUMENTED_IN",
  "RELATED_TO",
  "DEPENDS_ON",
];

function seededRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state += 0x6d2b79f5;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4_294_967_296;
  };
}

export function generateScaleFixture(
  nodeCount: number,
  edgeCount: number,
  seed = 20_260_818,
): GraphFixture {
  if (!Number.isInteger(nodeCount) || nodeCount < 2) {
    throw new Error("nodeCount must be an integer of at least 2");
  }
  if (!Number.isInteger(edgeCount) || edgeCount < nodeCount - 1) {
    throw new Error("edgeCount must be an integer >= nodeCount - 1");
  }

  const random = seededRandom(seed);
  const columns = Math.ceil(Math.sqrt(nodeCount));
  const nodes = Array.from({ length: nodeCount }, (_, index) => ({
    id: `scale-node-${index}`,
    label: `노드 ${index}`,
    kind: NODE_KINDS[index % NODE_KINDS.length],
    summary: `결정적 벤치마크 fixture의 ${index}번 노드`,
    x: (index % columns) * 42 + (random() - 0.5) * 10,
    y: Math.floor(index / columns) * 42 + (random() - 0.5) * 10,
  }));

  const edges: GraphFixture["edges"] = [];
  const pairs = new Set<string>();

  const addEdge = (sourceIndex: number, targetIndex: number) => {
    if (sourceIndex === targetIndex) {
      return false;
    }
    const key = `${sourceIndex}->${targetIndex}`;
    if (pairs.has(key)) {
      return false;
    }
    pairs.add(key);
    const index = edges.length;
    edges.push({
      id: `scale-edge-${index}`,
      source: `scale-node-${sourceIndex}`,
      target: `scale-node-${targetIndex}`,
      type: RELATIONS[index % RELATIONS.length],
      label: `관계 ${index}`,
    });
    return true;
  };

  for (let index = 1; index < nodeCount; index += 1) {
    addEdge(index - 1, index);
  }

  while (edges.length < edgeCount) {
    const source = Math.floor(random() * nodeCount);
    const target = Math.floor(random() * nodeCount);
    addEdge(source, target);
  }

  return { nodes, edges };
}

export function fixtureForTier(tierId: ScaleTierId): GraphFixture {
  const tier = SCALE_TIERS.find((candidate) => candidate.id === tierId);
  if (!tier) {
    throw new Error(`Unknown scale tier: ${tierId}`);
  }
  return generateScaleFixture(tier.nodes, tier.edges);
}
