import { activeId, date, productProtocol, record, runHandle, runResult, savedMessage, string, type SavedMessage } from "./private-runs";
import type { ConversationAnswerMode } from "./workspace-mode";

type Status = "active" | "archived";
export type Conversation = { thread_id: string; title: string; status: Status; view_revision: string; metadata_revision: string; updated_at: string; created_at: string };
export type Snapshot = Conversation & { draft: string; messages: SavedMessage[]; activeRun: string | null };
export type List = { items: Conversation[]; next: string | null };

export class ThreadRequestError extends Error {
  constructor(readonly status: number, readonly code?: string) { super("대화 요청을 완료하지 못했습니다."); }
}

const base = "/api/v1/conversations";
const threadPath = (id: string) => `${base}/${encodeURIComponent(id)}`;

function conversation(value: unknown, id?: string): Conversation {
  const row = record(value);
  const { status } = row;
  if ((status !== "active" && status !== "archived") || (id !== undefined && id !== row.thread_id)) throw new Error("다른 대화 응답");
  return { thread_id: string(row.thread_id), title: string(row.title), status, metadata_revision: string(row.metadata_revision),
    view_revision: string(row.view_revision), updated_at: date(row.updated_at), created_at: date(row.created_at) };
}

async function request(path: string, method = "GET", body?: unknown, revision?: string): Promise<unknown> {
  const headers = new Headers();
  if (revision) headers.set("If-Match", `"${revision}"`);
  if (body !== undefined) headers.set("Content-Type", "application/json");
  const response = await fetch(path, { method, headers, mode: "same-origin", credentials: "same-origin",
    cache: "no-store", redirect: "error", signal: AbortSignal.timeout(12000), body: body === undefined ? undefined : JSON.stringify(body) });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new ThreadRequestError(response.status, typeof data?.code === "string" ? data.code : undefined);
  }
  if (method === "DELETE") {
    if (response.status !== 204) throw new Error("삭제 미확인");
    return;
  }
  return response.json();
}

export function draftView(draft: string) {
  return { draft, selected_evidence: null, next_question_scope: { mode: "all_authorized" },
    graph: { dataset_id: null, generation: null, query: "", relation_types: [], selection: null, expanded_node_ids: [], viewport: { zoom: 1, pan: { x: 0, y: 0 } } },
    navigation: { project_id: null, open_facet_ids: [], selected_facet_id: null, stage: "overview" },
    panel: "answer", scroll_anchor: null, return_point: null };
}

// Fail closed if a future server returns richer view data. A draft-only write must never erase it.
function sameJson(actual: unknown, expected: unknown): boolean {
  if (actual === expected) return true;
  if (!actual || !expected || typeof actual !== "object" || typeof expected !== "object") return false;
  if (Array.isArray(actual) !== Array.isArray(expected)) return false;
  const a = actual as Record<string, unknown>;
  const b = expected as Record<string, unknown>;
  return Object.keys(a).length === Object.keys(b).length && Object.keys(b).every(key => Object.hasOwn(a, key) && sameJson(a[key], b[key]));
}

export async function listThreads(status: Status, cursor?: string): Promise<List> {
  const query = new URLSearchParams({ status });
  if (cursor) query.set("cursor", cursor);
  const page = record(await request(`${base}?${query}`));
  if (!Array.isArray(page.items) || (page.next_cursor !== null && typeof page.next_cursor !== "string")
      || page.completeness !== (page.next_cursor === null ? "complete" : "partial")) throw new Error("잘못된 대화 목록");
  return { items: page.items.map(item => {
    const row = conversation(item);
    activeId(record(item).active_run);
    if (row.status !== status) throw new Error("잘못된 대화 목록");
    return row;
  }), next: page.next_cursor };
}
export async function createThread(title: string) {
  return conversation(await request(base, "POST", title.trim() ? { title: title.trim() } : {}));
}
export async function readThreadMetadata(id: string): Promise<Conversation> {
  return conversation(await request(threadPath(id) + "?limit=1"), id);
}
export async function openThread(id: string): Promise<Snapshot> {
  try {
    return await readHistory(id);
  } catch (cause) {
    if (!(cause instanceof ThreadRequestError) || cause.code !== "cursor_expired") throw cause;
    return readHistory(id);
  }
}

async function readHistory(id: string): Promise<Snapshot> {
  let snapshot = record(await request(threadPath(id) + "?limit=100"));
  const row = conversation(snapshot, id);
  const draft = record(snapshot.view_state).draft;
  if (typeof draft !== "string" || !sameJson(snapshot.view_state, draftView(draft)) || snapshot.view_state_included !== true) throw new Error("지원하지 않는 대화 상태");
  const revision = string(snapshot.messages_revision);
  const activeRun = activeId(snapshot.active_run);
  const messages: SavedMessage[] = [];
  const cursors = new Set<string>();
  while (true) {
    if (!Array.isArray(snapshot.messages) || snapshot.messages_revision !== revision || snapshot.thread_id !== id) throw new Error("대화 이력이 변경되었습니다.");
    messages.push(...snapshot.messages.map(savedMessage));
    if (snapshot.next_cursor === null && snapshot.completeness === "complete") break;
    const cursor = string(snapshot.next_cursor);
    if (snapshot.completeness !== "partial" || cursors.has(cursor)) throw new Error("잘못된 대화 이력 페이지");
    cursors.add(cursor);
    const query = new URLSearchParams({ limit: "100", message_cursor: cursor });
    snapshot = record(await request(threadPath(id) + "?" + query));
    if (snapshot.view_state_included !== false || snapshot.view_state !== null) throw new Error("잘못된 대화 이력 페이지");
  }
  if (new Set(messages.map(m => m.runId)).size !== messages.length || new Set(messages.map(m => m.id)).size !== messages.length) throw new Error("중복된 문답");
  return { ...row, draft, activeRun, messages };
}

const runs = "/api/v1/agent/runs";
export async function submitQuestion(threadId: string, question: string, requestId: string, draftRevision: string, mode: ConversationAnswerMode) {
  const response = await request(runs, "POST", { protocol_version: productProtocol, client_request_id: requestId,
    thread_id: threadId, question, scope: { mode: "all_authorized" }, expected_answer_mode: mode }, draftRevision);
  return runHandle(response, threadId);
}
export async function pollRun(threadId: string, runId: string) {
  const response = record(await request(runs + "/" + encodeURIComponent(runId)));
  const handle = runHandle(response, threadId, runId);
  runResult(response);
  if (response.stream_phase !== (handle.pending ? "accepted" : "terminal")) throw new Error("지원하지 않는 실행 단계");
  return handle;
}
export async function cancelQuestion(runId: string) {
  const response = record(await request(runs + "/" + encodeURIComponent(runId) + "/cancel", "POST", { scope: "run" }));
  const { state } = response;
  if (response.run_id !== runId || response.scope !== "run" || (state !== "already_terminal" && state !== "cancel_requested")) throw new Error("취소 미확인");
  return state;
}
export async function saveDraft(row: Snapshot, draft: string): Promise<Snapshot> {
  const data = record(await request(`${threadPath(row.thread_id)}/view-state`, "PUT", draftView(draft), row.view_revision));
  if (data.thread_id !== row.thread_id) throw new Error("다른 대화 응답");
  return { ...row, draft, view_revision: string(data.view_revision), updated_at: date(data.saved_at) };
}
export async function moveThread(row: Conversation) {
  return conversation(await request(threadPath(row.thread_id), "PATCH", { status: row.status === "active" ? "archived" : "active" }, row.metadata_revision), row.thread_id);
}
// Match Python str.strip(), including NEL and the information separators.
export function normalizedTitle(title: string) {
  const whitespace = /[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]/;
  let start = 0, end = title.length;
  while (start < end && whitespace.test(title[start])) start++;
  while (end > start && whitespace.test(title[end - 1])) end--;
  return title.slice(start, end);
}
export async function renameThread(row: Conversation, title: string) {
  const normalized = normalizedTitle(title);
  if (!normalized || Array.from(normalized).length > 200) throw new RangeError("제목을 1~200자로 입력하세요.");
  return conversation(await request(threadPath(row.thread_id), "PATCH", { title: normalized }, row.metadata_revision), row.thread_id);
}
export async function deleteThread(row: Conversation) {
  await request(threadPath(row.thread_id), "DELETE", undefined, row.metadata_revision);
}
