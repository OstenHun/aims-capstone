import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { answerMatchesSnapshot, citationTargets, type GraphSnapshot } from "../graph/snapshot";
import { searchGraph } from "../graph/exploration";
import type { Answer, Citation } from "../lib/protocol";
import { AgentPanel } from "../components/AgentPanel";
import { GraphPanel } from "../components/GraphPanel";
import { References } from "../components/References";
import { memberFacetMode, memberInitialView, memberPath, openMemberBoard, openMemberProject, presentationGraph, visibleNodeIds } from "../graph/presentation";
import type { GraphEdgeData, GraphFixture, GraphNodeData } from "../graph/types";
import { diagramNodeLabel } from "../graph/diagramStyle";
import { HttpError, ServerUnreachableError, serverUnreachable } from "../lib/transport";
import { loadMemberView } from "../lib/graph";

const library: GraphNodeData = { id: "aims-notion-library", kind: "topic", label: "Aolda", summary: "조직 5개 · 문서 30건" };
const departments = [["dev", "개발팀", "projects", "프로젝트 보드"], ["infra", "인프라팀", "infra-issues", "인프라 이슈"],
  ["ops", "운영지원팀", "ops-meetings", "운영지원팀 회의"], ["exec", "임원진", "exec-meetings", "임원진 회의"],
  ["design", "디자인팀", "design-board", "디자인 보드"]] as const;
const tree: GraphFixture = {
  nodes: [library, ...departments.flatMap(([id, label, board, boardLabel]) => [
    { id: `dept:${id}`, kind: "topic" as const, label, summary: "활동 공간 1개" },
    { id: `board:${board}`, kind: "topic" as const, label: boardLabel, summary: "문서 0건" },
  ])],
  edges: departments.flatMap(([id, , board]) => [
    { id: `organizes:${id}`, source: library.id, target: `dept:${id}`, type: "organizes", label: "조직" },
    { id: `workspace:${board}`, source: `dept:${id}`, target: `board:${board}`, type: "workspace", label: "활동 공간" },
  ]),
};
const includes = (node: GraphNodeData): GraphEdgeData => ({ id: `includes:${node.id}`, source: "board:projects", target: node.id, type: "includes", label: "프로젝트" });
const project: GraphNodeData = { id: "project:acc", kind: "project", label: "ACC", summary: "문서 22건 · 최근 기록 2026-11-01" };
const documents = Array.from({ length: 22 }, (_, i) => ({
  id: `notion:document-${i}`, label: `문서 ${i + 1}`, kind: "document" as const,
  summary: "ACC · 2026-11-01 · Done", x: 0, y: 1000 + i * 200,
}));
const snapshot: GraphFixture = {
  nodes: [...tree.nodes, project, ...documents],
  edges: [...tree.edges, includes(project),
    ...documents.map(node => ({ id: `contains:${node.id}`, source: project.id, target: node.id, type: "contains", label: "프로젝트 문서" }))],
};
const projects = ["ACC", "AISE", "AHP 2차", "AIMS(Aolda Intelligence Management System)", "프로젝트 미지정", "IDS", "CRMS"]
  .map((label, i) => ({ id: `project:${i}`, kind: "project" as const, label, summary: `문서 ${i + 1}건` }));
const boardSnapshot: GraphFixture = { nodes: [...tree.nodes, ...projects], edges: [...tree.edges, ...projects.map(includes)] };

const facetLabels = ["배경과 목표", "기술과 선택 이유", "구조와 주요 기능", "현재 상태와 운영", "결과와 배운 점", "앞으로의 방향"];
const facetNodes: GraphNodeData[] = facetLabels.map((label, i) => ({ id: `facet:project:acc:f${i}`, kind: "facet", label, summary: `(결과) 요약 ${i} [1] · 기준 2026-11-29` }));
const pointNode: GraphNodeData = { id: "point:project:acc:f0:0", kind: "point", label: "검색 개선", summary: "(계획) 키워드 검색 [1]" };
const cited = [documents[0], documents[1]];
const facetEdges = facetNodes.map(node => ({ id: `has-facet:${node.id}`, source: project.id, target: node.id, type: "facet", label: "공통 항목" }));
const facetSnapshot: GraphFixture = {
  nodes: [...tree.nodes, project, { id: "docs:project:acc", kind: "topic", label: "문서 22건 · 날짜순", summary: "누르면 날짜순 목록이 펼쳐집니다" },
    ...facetNodes, pointNode, ...cited],
  edges: [...tree.edges, includes(project),
    { id: "folded:project:acc", source: project.id, target: "docs:project:acc", type: "folded", label: "문서 목록" },
    ...facetEdges,
    { id: "has-point:acc", source: facetNodes[0].id, target: pointNode.id, type: "point", label: "세부 항목" },
    { id: "evidence:a", source: pointNode.id, target: cited[0].id, type: "evidence", label: "근거 1" },
    { id: "evidence:b", source: facetNodes[0].id, target: cited[0].id, type: "evidence", label: "근거 1" },
    { id: "evidence:c", source: facetNodes[0].id, target: cited[1].id, type: "evidence", label: "근거 2" },
    { id: "evidence:d", source: facetNodes[3].id, target: cited[1].id, type: "evidence", label: "근거 1" }],
};

describe("development project facets", () => {
  it("places the six facets in fixed columns with an indented tree of points and cited documents", () => {
    expect(openMemberProject(facetSnapshot)?.id).toBe(project.id);
    expect(openMemberBoard(facetSnapshot)).toBeUndefined();
    expect(memberFacetMode(facetSnapshot)?.mode).toBe("facets");
    const graph = presentationGraph(facetSnapshot);
    const at = (id: string) => graph.nodes.find(node => node.id === id)!;
    const row = facetNodes.map(node => at(node.id));
    expect(row.map(node => node.label)).toEqual(facetLabels);
    // Two rows of three, in reading order; the second row starts below the first row's trees.
    const [first3, last3] = [row.slice(0, 3), row.slice(3)];
    for (const three of [first3, last3]) {
      expect(new Set(three.map(node => node.y)).size).toBe(1);
      expect(three.every((node, i) => i === 0 || node.x! > three[i - 1].x!)).toBe(true);
    }
    expect(last3.map(node => node.x)).toEqual(first3.map(node => node.x));
    const firstRowBottom = Math.max(...graph.nodes.filter(node => node.place === "right" && node.x! < first3[1].x! && node.y! < last3[0].y!).map(node => node.y!));
    expect(last3[0].y!).toBeGreaterThan(firstRowBottom);
    // The point hangs one step in under its facet, its document one more step in right below it,
    // and the document only the facet cites comes after, one step in.
    const [facet, point, first, second] = [at(facetNodes[0].id), at(pointNode.id), at(cited[0].id), at(cited[1].id)];
    expect(point.x!).toBeGreaterThan(facet.x!);
    expect(first.x!).toBeGreaterThan(point.x!);
    expect(second.x).toBe(point.x);
    expect(point.y! < first.y! && first.y! < second.y!).toBe(true);
    expect([facet, point, first, second].every(node => node.place === "right")).toBe(true);
    // Lines to a document under another facet are drawn only while their item is chosen.
    const cross = Object.fromEntries(graph.edges.filter(edge => edge.type === "evidence").map(edge => [edge.id, Boolean(edge.cross)]));
    expect(cross).toEqual({ "evidence:a": false, "evidence:b": false, "evidence:c": false, "evidence:d": true });
    // The first camera frames the project, its folded list and the first row of facets with their points.
    expect(memberInitialView(facetSnapshot)).toEqual([project.id, "docs:project:acc", ...facetNodes.slice(0, 3).map(node => node.id), pointNode.id]);
    expect(at(project.id).place).toBe("left");
  });
  it("keeps the facets above an unfolded document list and offers folding it again", () => {
    const listing: GraphFixture = {
      nodes: [...tree.nodes, project, ...facetNodes, ...documents],
      edges: [...tree.edges, includes(project), ...facetEdges,
        ...documents.map(node => ({ id: `contains:${node.id}`, source: project.id, target: node.id, type: "contains", label: "프로젝트 문서" }))],
    };
    expect(memberFacetMode(listing)?.mode).toBe("documents");
    const graph = presentationGraph(listing);
    const facetY = graph.nodes.find(node => node.kind === "facet")!.y!;
    expect(graph.nodes.filter(node => node.kind === "document").every(node => node.y! > facetY)).toBe(true);
    // The project's rail to its documents runs left of the facet row.
    const projectX = graph.nodes.find(node => node.id === project.id)!.x!;
    expect(graph.nodes.filter(node => node.kind === "facet").every(node => node.x! > projectX)).toBe(true);
    const html = renderToStaticMarkup(<GraphPanel appearance="light" snapshot={listing} selection={null} onSelect={() => {}} onOpenNode={() => {}} />);
    expect(html).toContain("문서 목록 접기");
  });
  it("details a chosen facet with its numbered documents and a report button, none for a facet without a record", () => {
    const wire = (graph: GraphFixture) => ({ ...graph, protocol_version: "aims.graph.synthetic.v0" as const, dataset_id: "aims-notion",
      generation: "g", bindings: [], example_question: "q", context_question: "q" });
    const details = (graph: GraphFixture, id: string) => renderToStaticMarkup(<AgentPanel snapshot={wire(graph)} member retrievalMode
      context={{ kind: "node", id, dataset_id: "aims-notion", generation: "g" }} contextLabel={graph.nodes.find(node => node.id === id)?.label} graphPending={false} panel="details" onPanel={() => {}}
      onNewConversation={() => {}} onQuestion={() => {}} onClearContext={() => {}} onView={() => {}} onCitation={() => {}} onReport={async () => "reported" as const} />);
    const chosen = details(facetSnapshot, facetNodes[0].id);
    expect(chosen).toContain("(결과) 요약 0 [1]");
    expect(chosen).toContain("근거 1 · 문서 1");
    expect(chosen).toContain("근거 2 · 문서 2");
    expect(chosen).toContain("틀린 내용 신고");
    // A selected facet scopes the next question to the documents it cites.
    expect(chosen).toContain("찾는 범위 · 「배경과 목표」 먼저");
    const empty: GraphFixture = { ...facetSnapshot, nodes: facetSnapshot.nodes.map(node => node.id === facetNodes[1].id ? { ...node, summary: "기록 없음 — 근거를 찾지 못했습니다" } : node) };
    expect(details(empty, facetNodes[1].id)).not.toContain("틀린 내용 신고");
    const map = renderToStaticMarkup(<GraphPanel appearance="light" snapshot={facetSnapshot} selection={null} onSelect={() => {}} onOpenNode={() => {}} />);
    expect(map).toContain("문서 22건 · 날짜순 펼치기");
  });
});

describe("member document graph", () => {
  it("draws the organization from the design: Aolda, departments, then their workspaces", () => {
    const graph = presentationGraph(tree);
    expect(openMemberProject(tree)).toBeUndefined();
    expect(openMemberBoard(tree)).toBeUndefined();
    expect(visibleNodeIds(graph, "overview", [])).toEqual(tree.nodes.map(node => node.id));
    const at = (id: string) => graph.nodes.find(node => node.id === id)!;
    const departmentRow = departments.map(([id]) => at(`dept:${id}`));
    expect(new Set(departmentRow.map(node => node.y)).size).toBe(1);
    expect(departmentRow.every(node => node.y! > at(library.id).y!)).toBe(true);
    for (const [id, , board] of departments) {
      expect(at(`board:${board}`).x).toBe(at(`dept:${id}`).x);
      expect(at(`board:${board}`).y!).toBeGreaterThan(at(`dept:${id}`).y!);
    }
    expect(graph.edges).toEqual(tree.edges);
    expect(memberPath(tree, "board:projects")).toEqual(["Aolda", "개발팀", "프로젝트 보드"]);
  });
  it("lists an opened workspace's projects in rows below the tree without overlap", () => {
    const graph = presentationGraph(boardSnapshot);
    expect(openMemberBoard(boardSnapshot)?.id).toBe("board:projects");
    const placed = graph.nodes.filter(node => node.kind === "project");
    expect(new Set(placed.map(node => `${node.x},${node.y}`)).size).toBe(placed.length);
    const lowest = Math.max(...graph.nodes.filter(node => node.id.startsWith("board:")).map(node => node.y!));
    expect(placed.every(node => node.y! > lowest)).toBe(true);
    expect(graph.edges.some(edge => edge.type === "includes")).toBe(false);
  });
  it("opens one project with its documents and starts the camera at its first rows", () => {
    expect(openMemberProject(snapshot)?.id).toBe(project.id);
    expect(memberPath(snapshot, project.id)).toEqual(["Aolda", "개발팀", "프로젝트 보드", "ACC"]);
    expect(memberInitialView(snapshot)).toEqual(["board:projects", project.id, ...documents.slice(0, 8).map(node => node.id)]);
    const short = { nodes: snapshot.nodes.slice(0, tree.nodes.length + 4), edges: snapshot.edges.slice(0, tree.edges.length + 4) };
    expect(memberInitialView(short)).toBeUndefined();
    expect(memberInitialView(snapshot, documents[15].id)).toEqual([documents[15].id]);
    expect(memberInitialView(snapshot, project.id)).toEqual(memberInitialView(snapshot));
  });
  it("wraps long project names narrower so grid neighbours do not touch", () => {
    const label = diagramNodeLabel("ABS (Aolda Blog Service) - 2차 개선", "project");
    expect(label.split("\n").length).toBeLessThanOrEqual(3);
    const cells = (line: string) => Array.from(line).reduce((sum, glyph) => sum + (/[^\x00-\x7f]/.test(glyph) ? 2 : 1), 0);
    expect(label.split("\n").every(line => cells(line) <= 18)).toBe(true);
    expect(diagramNodeLabel("팀 프로젝트관리도구 개선", "project")).toBe("팀\n프로젝트관리도구\n개선");
    expect(diagramNodeLabel("A".repeat(55), "project").split("\n").every(line => cells(line) <= 18)).toBe(true);
    expect(diagramNodeLabel("ABS (Aolda Blog Service) - 2차 개선")).toBe(diagramNodeLabel("ABS (Aolda Blog Service) - 2차 개선", "document"));
  });
  it("adds the record date to short document titles on the canvas only", () => {
    const short = { ...documents[0], label: "0315 회의", summary: "ACC · 2026-03-15 · Done — 배포 일정" };
    const long = { ...documents[1], label: "예시 서비스 인증 흐름 정리", summary: "ACC · 2026-04-30 · Done" };
    const graph = presentationGraph({ nodes: [...tree.nodes, project, short, long], edges: snapshot.edges.filter(edge =>
      edge.type !== "contains" || [short.id, long.id].includes(edge.target)) });
    expect(graph.nodes.find(node => node.id === short.id)?.label).toBe("0315 회의 · 2026-03-15");
    expect(graph.nodes.find(node => node.id === long.id)?.label).toBe(long.label);
  });
  it("uses only the published nodes and edges and keeps the original snapshot intact", () => {
    const before = structuredClone(snapshot);
    const graph = presentationGraph(snapshot);
    expect(graph.nodes.map(node => node.id).sort()).toEqual(snapshot.nodes.map(node => node.id).sort());
    expect(graph.nodes.filter(node => node.kind === "document").every(node => node.label.startsWith("문서 "))).toBe(true);
    expect(graph.edges).toEqual(snapshot.edges);
    expect(snapshot).toEqual(before);
    expect(new Set(graph.nodes.map(node => `${node.x},${node.y}`)).size).toBe(graph.nodes.length);
    const opened = graph.nodes.find(node => node.id === project.id)!;
    expect(graph.nodes.filter(node => node.kind === "document").every(node => node.x! > opened.x! && node.y! > opened.y!)).toBe(true);
    expect(new Set(visibleNodeIds(graph, "overview", []))).toEqual(new Set(snapshot.nodes.map(node => node.id)));
  });
  it("highlights exact member evidence and keeps other chunks document-only and searchable", () => {
    const citation: Citation = { evidence_id: "E-first", source_id: documents[0].id, source_version: "rev-1",
      locator: { block_id: "first-block", start: 0, end: 10 } };
    const target = { kind: "node" as const, id: documents[0].id };
    const graph: GraphSnapshot = { ...snapshot, protocol_version: "aims.graph.synthetic.v0",
      dataset_id: "aims-notion", generation: "corpus-1", example_question: "문서 찾기", context_question: "내용은?",
      bindings: [{ citation, targets: [target] }] };
    const answer = (c: Citation) => ({ generation: graph.generation, citations: [c] }) as Answer;
    expect(citationTargets(graph, answer(citation), citation)).toEqual([target]);
    const later = { ...citation, evidence_id: "E-later", locator: { block_id: "another-block", start: 30, end: 48 } };
    expect(answerMatchesSnapshot(graph, answer(later))).toBe(true);
    expect(citationTargets(graph, answer(later), later)).toEqual([]);
    expect(searchGraph(graph, documents[0].label, ["contains"]).nodes).toContainEqual(documents[0]);
    const forged = { ...later, evidence_id: citation.evidence_id };
    expect(answerMatchesSnapshot(graph, answer(forged))).toBe(false);
    expect(citationTargets(graph, { ...answer(citation), generation: "old" }, citation)).toEqual([]);
  });
  it("names the organization, the opened workspace and project in controls without synthetic instructions", () => {
    const overview = renderToStaticMarkup(<GraphPanel appearance="light" snapshot={tree} selection={null} onSelect={() => undefined} />);
    expect(overview).toContain('aria-label="Aolda 조직 지도"');
    expect(overview).toContain("조직 지도");
    expect(overview).toContain("활동 공간을 누르면 프로젝트가, 프로젝트를 누르면 공통 항목이나 문서가 펼쳐집니다.");
    // The map search reads document titles; body text is asked in the question box.
    expect(overview).toContain("문서 제목 검색");
    const board = renderToStaticMarkup(<GraphPanel appearance="light" snapshot={boardSnapshot} selection={null} onSelect={() => undefined} />);
    expect(board).toContain("프로젝트 보드 접기");
    expect(board).toContain("Aolda / 개발팀 / 프로젝트 보드");
    const opened = renderToStaticMarkup(<GraphPanel appearance="light" snapshot={snapshot} selection={null} onSelect={() => undefined}
      projectPaging={{ older: true, newer: false, onOlder() {}, onNewest() {} }} />);
    expect(opened).toContain("ACC 접기");
    expect(opened).toContain("이전 문서 더 보기");
    expect(opened).not.toContain("최신 문서로");
    expect(opened).toContain("Aolda / 개발팀 / 프로젝트 보드 / ACC · 문서 22건 표시");
    // Relation rows are not search results for members.
    expect(opened).not.toContain("edge-mark");
    expect(overview + board + opened).not.toMatch(/AMS|Thanos|조직은 화면용 안내|합성 자료/);
  });
  it("shows map loading and failure notices right above the map, not below its tools", () => {
    const notice = "AIMS 서버에 연결하지 못했습니다. 연결을 확인한 뒤 다시 눌러 주세요.";
    const markup = renderToStaticMarkup(<GraphPanel appearance="light" snapshot={tree} selection={null} onSelect={() => undefined} documentFeedback={notice} />);
    expect(markup.split(notice)).toHaveLength(2);
    expect(markup.indexOf(notice)).toBeLessThan(markup.indexOf("graph-stage"));
  });
  it("tells a server that did not answer apart from one that refused or lost a page", () => {
    expect(serverUnreachable(new ServerUnreachableError())).toBe(true);
    expect(serverUnreachable(new DOMException("timed out", "TimeoutError"))).toBe(true);
    // A body that arrived but could not be read is not a connection problem.
    expect(serverUnreachable(new TypeError("The encoded data was not valid"))).toBe(false);
    expect(serverUnreachable(new HttpError(502))).toBe(true);
    expect(serverUnreachable(new HttpError(504))).toBe(true);
    // 503 is a stale page position on the member map, and denials are not connection problems.
    for (const status of [401, 403, 404, 422, 500, 503]) expect(serverUnreachable(new HttpError(status))).toBe(false);
    expect(serverUnreachable(new DOMException("aborted", "AbortError"))).toBe(false);
  });
  it("reports a map request that got no response as an unreachable server", async () => {
    const refused = (() => Promise.reject(new TypeError("Failed to fetch"))) as unknown as typeof fetch;
    await expect(loadMemberView(new AbortController().signal, { expand: "board:projects" }, refused)).rejects.toBeInstanceOf(ServerUnreachableError);
    const stopped = new AbortController(); stopped.abort();
    const aborted = ((_: string, init: RequestInit) => Promise.reject(init.signal!.reason)) as unknown as typeof fetch;
    await expect(loadMemberView(stopped.signal, { expand: "board:projects" }, aborted)).rejects.not.toBeInstanceOf(ServerUnreachableError);
  });
  it("offers a map lookup and Notion link even when the citation is outside the current map", () => {
    const citation: Citation = {
      evidence_id: "E-notion", source_id: "notion:12345678-1234-4321-8123-123456789abc",
      source_version: "rev-1", locator: { block_id: "98765432-4321-4321-8432-cba987654321", start: 0, end: 10 },
    };
    function render(source: Citation, member: boolean) {
      const answer = { citations: [source], claims: [{ part_index: 0, evidence_ids: [source.evidence_id] }] } as Answer;
      return renderToStaticMarkup(<References answer={answer} visibleParts={1} member={member} onCitation={() => undefined} />);
    }
    const markup = render(citation, true);
    expect(markup).toContain('href="https://www.notion.so/12345678123443218123123456789abc#98765432432143218432cba987654321"');
    expect(markup).toContain('target="_blank" rel="noopener noreferrer"');
    expect(markup).toContain("그래프에서 근거 확인");
    expect(render(citation, false)).not.toContain("Notion 원문 열기");
    expect(render({ ...citation, locator: { ...citation.locator, block_id: "unexpected" } }, true)).not.toContain("Notion 원문 열기");
  });
});
