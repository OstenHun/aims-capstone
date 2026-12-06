import type { NodeKind } from "./types";

// Preserve the PoC's semantic node colors in both appearances.
export const NODE_COLORS: Record<NodeKind, string> = { project: "#38bdf8", decision: "#a78bfa", technology: "#22c55e", rationale: "#f59e0b", document: "#fb7185", topic: "#94a3b8", facet: "#2dd4bf", point: "#5eead4" };
export const EXPLORER_NODE_COLORS: Record<NodeKind, string> = { project: "#1572b8", decision: "#7056c7", technology: "#16805d", rationale: "#c67a08", document: "#d45169", topic: "#64748b", facet: "#0f766e", point: "#14918a" };
export const KIND_LABELS: Record<NodeKind, string> = { project: "프로젝트", decision: "결정", technology: "기술", rationale: "근거", document: "문서", topic: "주제", facet: "공통 항목", point: "세부 항목" };
