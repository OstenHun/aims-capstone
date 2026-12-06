import type {
  FocusSubgraphCommand,
  GraphAdapter,
  GraphCommandResult,
  GraphTransitionOptions,
} from "@/graph/types";

function mergeResults(
  commandId: string,
  results: GraphCommandResult[],
): GraphCommandResult {
  const terminal = results.find((result) =>
    ["superseded", "cancelled", "failed"].includes(result.status),
  );
  return {
    commandId,
    status: terminal?.status ?? "completed",
    missingNodeIds: Array.from(
      new Set(results.flatMap((result) => result.missingNodeIds)),
    ),
    missingEdgeIds: Array.from(
      new Set(results.flatMap((result) => result.missingEdgeIds)),
    ),
    message: terminal?.message,
  };
}

export async function executeFocusSubgraphCommand(
  adapter: GraphAdapter,
  command: FocusSubgraphCommand,
  reducedMotion: boolean,
  shouldContinue: () => boolean = () => true,
): Promise<GraphCommandResult> {
  adapter.cancel("superseded");
  const options: GraphTransitionOptions = {
    commandId: command.command_id,
    durationMs: reducedMotion ? 0 : command.transition.duration_ms,
    easing: "ease-in-out",
    reducedMotion,
  };
  const results: GraphCommandResult[] = [];

  const cancelled = (): GraphCommandResult => ({
    commandId: command.command_id,
    status: "cancelled",
    missingNodeIds: [],
    missingEdgeIds: [],
    message: "사용자 조작으로 그래프 자동 포커스를 취소했습니다.",
  });
  const continueOrCancel = () => shouldContinue();

  if (!continueOrCancel()) return cancelled();

  results.push(await adapter.filterRelations(command.relation_types, options));
  if (!continueOrCancel()) return cancelled();
  results.push(
    await adapter.highlight(
      command.targets.node_ids,
      command.targets.edge_ids,
      options,
    ),
  );
  if (!continueOrCancel()) return cancelled();
  results.push(
    await adapter.dimUnrelated(
      command.targets.node_ids,
      command.targets.edge_ids,
      command.emphasis.dim_others,
      command.emphasis.hide_unrelated_edges,
      options,
    ),
  );
  if (!continueOrCancel()) return cancelled();

  const focusResult = await adapter.focus(
    command.targets.node_ids,
    options,
    undefined,
    command.view.padding_px,
  );
  if (!continueOrCancel()) return cancelled();
  results.push(focusResult);

  const noTargetsFound =
    focusResult.missingNodeIds.length === command.targets.node_ids.length;
  if (
    noTargetsFound &&
    focusResult.status === "failed" &&
    command.fallback === "show_overview"
  ) {
    const resetResult = await adapter.reset(options);
    const merged = mergeResults(command.command_id, [
      ...results.slice(0, -1),
      resetResult,
    ]);
    return {
      ...merged,
      missingNodeIds: Array.from(
        new Set([...merged.missingNodeIds, ...focusResult.missingNodeIds]),
      ),
      missingEdgeIds: Array.from(
        new Set([...merged.missingEdgeIds, ...focusResult.missingEdgeIds]),
      ),
      message:
        merged.status === "completed"
          ? "대상을 찾지 못해 전체 그래프를 표시했습니다."
          : merged.message ??
            resetResult.message ??
            "대상을 찾지 못했고 전체 그래프를 복구하지 못했습니다.",
    };
  }

  const merged = mergeResults(command.command_id, results);
  if (
    merged.status === "completed" &&
    (merged.missingNodeIds.length || merged.missingEdgeIds.length)
  ) {
    merged.message = "일부 대상을 찾지 못했지만 확인 가능한 경로를 표시했습니다.";
  }
  return merged;
}
