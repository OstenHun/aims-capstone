import { afterEach, expect, it, vi } from "vitest";
import { draftView, openThread } from "../lib/private-threads";
import { savedMessage } from "../lib/private-runs";

afterEach(() => vi.unstubAllGlobals());
const timestamp = "2026-11-08T02:00:00Z";
const firstPage = { thread_id: "A", title: "질문", status: "active", view_revision: "v1", metadata_revision: "m1",
  updated_at: timestamp, created_at: timestamp, active_run: null, messages_revision: "p1", messages: [],
  view_state: draftView("이어 쓰기"), view_state_included: true, next_cursor: "cursor", completeness: "partial" };

it("restarts a read once when a concurrent completion expires the message cursor", async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json(firstPage))
    .mockResolvedValueOnce(Response.json({ code: "cursor_expired" }, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ ...firstPage, messages_revision: "p2", next_cursor: null, completeness: "complete" }));
  vi.stubGlobal("fetch", fetcher);
  expect((await openThread("A")).draft).toBe("이어 쓰기");
  expect(fetcher).toHaveBeenCalledTimes(3);
  expect(fetcher.mock.calls.every(call => call[1].method === "GET")).toBe(true);
});

it("rejects unsaved answers, unverified ranges and a claim with no matching citation", () => {
  const citation = { evidence_id: "e", source_id: "s", source_version: "v", verification: "verified", citation_precision: "block_range",
    locator: { block_id: "b", start: 0, end: 2 } };
  const answer = { answer_id: "a", bundle_id: "b", generation: "g", claims: [{ part_index: 0, evidence_ids: ["e"] }],
    citations: [citation], parts: ["발췌"] };
  const row = { message_id: "m", run_id: "r", question: "질문", scope: { mode: "all_authorized" }, graph_context: null,
    state: "completed", save_state: "saved", reason_code: null, error: null, result_availability: "available", created_at: timestamp, answer };
  expect(savedMessage(row).answer?.parts).toEqual(["발췌"]);
  expect(() => savedMessage({ ...row, save_state: "pending" })).toThrow();
  expect(() => savedMessage({ ...row, answer: { ...answer, citations: [{ ...citation, verification: "unverified" }] } })).toThrow();
  expect(() => savedMessage({ ...row, answer: { ...answer, claims: [{ part_index: 0, evidence_ids: ["other"] }] } })).toThrow();
  const general = { ...answer, answer_id: "chat-r", bundle_id: "general-chat-no-retrieval", generation: "general-chat-v1",
    mode: "general_chat", claims: [], citations: [], parts: ["일반 답변 본문"] };
  expect(savedMessage({ ...row, answer: general }).answer).toEqual(general);
  expect(() => savedMessage({ ...row, answer: { ...general, citations: [citation] } })).toThrow();
  expect(() => savedMessage({ ...row, answer: { ...general, claims: answer.claims } })).toThrow();
  expect(() => savedMessage({ ...row, answer: { ...general, mode: "verified" } })).toThrow();
});
