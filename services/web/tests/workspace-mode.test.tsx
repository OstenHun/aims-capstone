import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { AgentPanel } from "../components/AgentPanel";
import { MemberCitationSource } from "../components/MemberCitationSource";
import type { Citation } from "../lib/protocol";
import { SampleRecords } from "../lib/sample-records";
import { loadGraph } from "../lib/graph";
import { PROTOCOL } from "../lib/protocol";
import { loadWorkspaceMode } from "../lib/workspace-mode";
import graphWire from "./graph-wire.json";

const signal = () => new AbortController().signal;
const health = { status: "ok", protocol_version: PROTOCOL };
const json = (body: unknown) => vi.fn<typeof fetch>().mockImplementation(async () => Response.json(body));

it("recognizes member retrieval from server health and keeps demo/private workspaces distinct", async () => {
  expect(await loadWorkspaceMode(signal(), json({ ...health, retrieval_backend: "qdrant", conversation_answer_mode: "general_chat" })))
    .toEqual({ workspace: "member", answerMode: "disabled" });
  // The demo server runs the member workspace over made-up records, which have no Notion pages.
  expect(await loadWorkspaceMode(signal(), json({ ...health, retrieval_backend: "demo" })))
    .toEqual({ workspace: "member", answerMode: "disabled", sampleRecords: true });
  expect(await loadWorkspaceMode(signal(), json(health))).toEqual({ workspace: "demo", answerMode: "disabled" });
  for (const mode of ["general_chat", "example_citations", undefined, "future_mode"] as const) {
    const response = json({ ...health, conversation_workspace: "local-drafts", conversation_answer_mode: mode });
    expect(await loadWorkspaceMode(signal(), response)).toEqual({
      workspace: "private-drafts", answerMode: mode === "general_chat" || mode === "example_citations" ? mode : "unknown",
    });
  }
  await expect(loadWorkspaceMode(signal(), json({ ...health, retrieval_backend: "unknown" }))).rejects.toThrow();
  await expect(loadWorkspaceMode(signal(), json({}))).rejects.toThrow();
});

it("requests the shared member map and refuses a demo snapshot on that route", async () => {
  const data = structuredClone(graphWire.snapshot);
  const mock = json(data);
  await expect(loadGraph(signal(), mock, true)).rejects.toThrow();
  expect(mock.mock.calls[0][0]).toBe("/experimental/graph?thread_id=aims-member-map");
  expect((await loadGraph(signal(), mock)).dataset_id).toBe(data.dataset_id);
  const nodes = [
    { ...data.nodes[1], id: "aims-notion-library", kind: "topic" },
    { ...data.nodes[0], id: "project:acc", kind: "project" },
  ];
  const source = { ...data, dataset_id: "aims-notion", nodes, edges: [], bindings: [] };
  expect((await loadGraph(signal(), json(source), true)).nodes).toEqual(nodes);
});

it.each([[true, "Aolda에 물어보기", "AMS의 기술 선택"], [false, "AMS의 기술 선택", "Aolda에 물어보기"]] as const)(
  "shows the right question and source labels for member=%s", (member, title, otherTitle) => {
    const html = renderToStaticMarkup(<AgentPanel member={member} retrievalMode threadId="example" panel="answer"
      graphPending={false} onNewConversation={() => {}} onClearContext={() => {}} onQuestion={() => {}}
      onPanel={() => {}} onView={() => {}} onCitation={() => {}} />);
    expect(html).toContain(title);
    expect(html).not.toContain(otherTitle);
    if (member) expect(html).not.toMatch(/AMS|Thanos|합성/);
    // Members see where a question is searched and that the map search reads titles only.
    if (member) expect(html).toContain("찾는 범위 · 볼 수 있는 Notion 문서 전체");
    else expect(html).not.toContain("찾는 범위");
  });

it("asks a member's question within the selected project first", () => {
  const context = { kind: "node" as const, id: "project:acc", dataset_id: "aims-notion-library", generation: "g1" };
  const html = renderToStaticMarkup(<AgentPanel member retrievalMode threadId="example" panel="answer" context={context} contextLabel="ACC"
    graphPending={false} onNewConversation={() => {}} onClearContext={() => {}} onQuestion={() => {}}
    onPanel={() => {}} onView={() => {}} onCitation={() => {}} />);
  expect(html).toContain("찾는 범위 · 「ACC」 먼저, 없으면 볼 수 있는 문서 전체");
  expect(html).toContain("범위 해제");
  expect(html).not.toContain("선택한 항목의 근거 질문하기");
});

it("tells demo visitors that a made-up record has no Notion page", () => {
  const citation: Citation = {
    evidence_id: "E-demo", source_id: "notion:12345678-1234-4321-8123-123456789abc",
    source_version: "demo-1", locator: { block_id: "98765432-4321-4321-8432-cba987654321", start: 0, end: 10 },
  };
  const real = renderToStaticMarkup(<MemberCitationSource citation={citation} />);
  const sample = renderToStaticMarkup(<SampleRecords.Provider value><MemberCitationSource citation={citation} /></SampleRecords.Provider>);
  expect(real).toContain("Notion 원문 열기");
  expect(sample).not.toContain("Notion 원문 열기");
  expect(sample).toContain("시연용 가짜 문서라 Notion 원문이 없습니다.");
});