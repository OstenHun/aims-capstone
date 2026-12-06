"use client";

import { forwardRef } from "react";

import { CytoscapeGraph } from "@/graph/adapters/CytoscapeGraph";
import { G6Graph } from "@/graph/adapters/G6Graph";
import type { GraphRendererProps } from "@/graph/adapters/shared";
import type { GraphAdapter, RendererKind } from "@/graph/types";

interface GraphSurfaceProps extends GraphRendererProps {
  renderer: RendererKind;
  onUserInteraction?: () => void;
}

export const GraphSurface = forwardRef<GraphAdapter, GraphSurfaceProps>(
  function GraphSurface(
    { renderer, onUserInteraction, ...rendererProps },
    forwardedRef,
  ) {
    return (
      <div
        className="graph-surface"
        onPointerDownCapture={onUserInteraction}
        onWheel={onUserInteraction}
        onKeyDown={onUserInteraction}
        tabIndex={0}
        data-renderer={renderer}
      >
        {renderer === "cytoscape" ? (
          <CytoscapeGraph ref={forwardedRef} {...rendererProps} />
        ) : (
          <G6Graph ref={forwardedRef} {...rendererProps} />
        )}
      </div>
    );
  },
);
