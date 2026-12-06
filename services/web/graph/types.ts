// facet: one of a development project's six common items; point: a sub-item the node builder wrote.
export type NodeKind = "project" | "decision" | "rationale" | "document" | "technology" | "topic" | "facet" | "point";
export type Appearance = "dark" | "light";
/** place: the label sits right of the node (items stacked in a column) or left of it (a node whose lines leave downward). */
export type GraphNodeData = { id: string; label: string; kind: NodeKind; summary: string; x?: number; y?: number; place?: "right" | "left" };
/** cross: an evidence line to a document shown under another item; drawn only while its item is chosen. */
export type GraphEdgeData = { id: string; source: string; target: string; type: string; label: string; cross?: boolean };
export type GraphFixture = { nodes: GraphNodeData[]; edges: GraphEdgeData[] };
export type Selection = { kind: "node" | "edge"; id: string };
export type Viewport = { zoom: number; x: number; y: number };
export type MapStage = "overview" | "project" | "technology" | "background" | "architecture" | "operations" | "outcomes" | "direction";
export type Exploration = { selection: Selection | null; relations: string[]; query: string; viewport: Viewport; stage?: MapStage; revealed?: string[]; mapView?: "overview" | "focus" };
