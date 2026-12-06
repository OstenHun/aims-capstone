import type { GraphAdapter, GraphTransitionOptions, GraphViewport as Viewport } from "@/graph/types";

export async function guardedRestoreGraph(args: {
  adapter: GraphAdapter | null;
  isCurrent: () => boolean;
  relationTypes: string[];
  viewport: Viewport | null;
  targets: { nodes: string[]; edges: string[] } | null;
  options: () => GraphTransitionOptions;
  clearEmphasis?: boolean;
}): Promise<boolean> {
  const { adapter, isCurrent, relationTypes, viewport, targets, options, clearEmphasis } = args;
  if (clearEmphasis) {
    await adapter?.dimUnrelated([], [], false, false, options());
    if (!isCurrent()) return false;
  }
  await adapter?.filterRelations(relationTypes.length ? relationTypes : ["__none__"], options());
  if (!isCurrent()) return false;
  if (viewport) await adapter?.setViewport?.(viewport);
  if (!isCurrent()) return false;
  if (targets) await adapter?.highlight(targets.nodes, targets.edges, options());
  return isCurrent();
}
