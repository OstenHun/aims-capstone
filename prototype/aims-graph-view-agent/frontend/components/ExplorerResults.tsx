import type { GraphFixture } from "@/graph/types";
import type { Selection } from "@/lib/explorerState";

type Props = {
  matches: GraphFixture;
  graph: GraphFixture;
  selection: Selection | null;
  ready: boolean;
  searching: boolean;
  onSelect: (selection: Selection) => void;
};

/** The same keyboard-accessible list serves search and small-screen exploration. */
export function ExplorerResults({ matches, graph, selection, ready, searching, onSelect }: Props) {
  const nodes = new Map(graph.nodes.map(node => [node.id, node]));
  return <div className="companion explorer-results">
    <p className="results-description">{searching ? "검색과 관계 필터에 맞는 목록입니다. 지도의 전체 맥락은 유지됩니다." : "항목을 선택해 지도에서 강조하고 근거를 확인하세요."}</p>
    <div className="results-columns">
      <section aria-label="자료와 기술 검색 결과">
        <h3>자료·기술 <span>{matches.nodes.length}</span></h3>
        {!matches.nodes.length && <p>일치하는 자료·기술이 없습니다.</p>}
        <ul>{matches.nodes.map(node => <li key={node.id}>
          <button id={`node:${node.id}`} disabled={!ready} aria-pressed={selection?.kind === "node" && selection.id === node.id} onClick={() => onSelect({ kind: "node", id: node.id })}>
            {node.label}<small>{node.summary}</small>
          </button>
        </li>)}</ul>
      </section>
      <section aria-label="관계 검색 결과">
        <h3>관계 <span>{matches.edges.length}</span></h3>
        {!matches.edges.length && <p>현재 검색·필터에 표시할 관계가 없습니다.</p>}
        <ul>{matches.edges.map(edge => <li key={edge.id}>
          <button id={`edge:${edge.id}`} disabled={!ready} aria-pressed={selection?.kind === "edge" && selection.id === edge.id} onClick={() => onSelect({ kind: "edge", id: edge.id })}>
            <span>{nodes.get(edge.source)?.label ?? edge.source}</span><strong>→ {edge.label} →</strong><span>{nodes.get(edge.target)?.label ?? edge.target}</span>
          </button>
        </li>)}</ul>
      </section>
    </div>
  </div>;
}
