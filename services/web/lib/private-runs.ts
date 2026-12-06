import type { Answer, Citation } from "./protocol";

export const productProtocol = "aims.product.draft.v0";
const states = ["accepted", "running", "persisting", "cancelling", "completed", "abstained", "cancelled", "error", "interrupted"] as const;
const reasons = ["no_evidence", "conflicting_evidence", "partial_result_not_approved"];
type State = typeof states[number];
export type SavedAnswer = Answer & { parts: string[]; mode?: "general_chat" };
export type RunResult = { state: State; answer: SavedAnswer | null; reason: string | null; unavailable: boolean };
export type SavedMessage = RunResult & { id: string; runId: string; question: string };
export type RunHandle = { runId: string; state: State; pending: boolean };

function check(condition: unknown): asserts condition {
  if (!condition) throw new Error("지원하지 않는 문답 데이터");
}
export function record(value: unknown): Record<string, unknown> {
  check(value && typeof value === "object" && !Array.isArray(value));
  return value as Record<string, unknown>;
}
export function string(value: unknown): string {
  check(typeof value === "string" && value.length > 0);
  return value;
}
export function date(value: unknown): string {
  const text = string(value);
  check(Number.isFinite(Date.parse(text)));
  return text;
}
function list(value: unknown): unknown[] {
  check(Array.isArray(value) && value.length > 0);
  return value;
}
function index(value: unknown): number {
  check(typeof value === "number" && Number.isSafeInteger(value) && value >= 0);
  return value;
}

function citation(value: unknown): Citation {
  const c = record(value);
  check(c.citation_precision === "block_range" && c.verification === "verified");
  const loc = record(c.locator);
  const start = index(loc.start);
  const end = index(loc.end);
  check(end > start);
  return { evidence_id: string(c.evidence_id), source_id: string(c.source_id), source_version: string(c.source_version),
    locator: { block_id: string(loc.block_id), start, end } };
}

function savedAnswer(value: unknown): SavedAnswer {
  const a = record(value);
  const parts = list(a.parts).map(string);
  if (a.mode === "general_chat") {
    check(Array.isArray(a.citations) && a.citations.length === 0 && Array.isArray(a.claims) && a.claims.length === 0);
    check(a.bundle_id === "general-chat-no-retrieval" && a.generation === "general-chat-v1");
    check(parts.length === 1 && parts[0].trim() && Array.from(parts[0]).length <= 8000);
    return { mode: "general_chat", answer_id: string(a.answer_id), bundle_id: string(a.bundle_id),
      generation: string(a.generation), claims: [], citations: [], parts };
  }
  check(a.mode === undefined);
  const citations = list(a.citations).map(citation);
  const ids = new Set(citations.map(item => item.evidence_id));
  check(ids.size === citations.length);
  const claims = list(a.claims).map((value, i) => {
    const claim = record(value);
    const evidence = list(claim.evidence_ids).map(string);
    check(claim.part_index === i && new Set(evidence).size === evidence.length && evidence.every(id => ids.has(id)));
    return { part_index: i, evidence_ids: evidence };
  });
  check(claims.length === parts.length && new Set(claims.flatMap(item => item.evidence_ids)).size === ids.size);
  return { answer_id: string(a.answer_id), bundle_id: string(a.bundle_id), generation: string(a.generation), claims, citations, parts };
}

function runState(row: Record<string, unknown>): State {
  const state = states.find(s => s === row.state);
  check(state);
  if (["accepted", "running", "persisting", "cancelling"].includes(state)) check(row.save_state === "pending");
  else if (state === "error" || state === "interrupted") check(row.save_state === "saved" || row.save_state === "failed");
  else check(row.save_state === "saved");
  return state;
}

export function activeId(value: unknown): string | null {
  if (value === null) return null;
  const row = record(value);
  runState(row);
  date(row.updated_at);
  check(row.save_state === "pending");
  return string(row.run_id);
}
export function runHandle(value: unknown, threadId: string, runId?: string): RunHandle {
  const row = record(value);
  check(row.protocol_version === productProtocol && row.thread_id === threadId);
  index(row.snapshot_seq);
  const id = string(row.run_id);
  check(!runId || runId === id);
  return { runId: id, state: runState(row), pending: row.save_state === "pending" };
}
export function runResult(row: Record<string, unknown>): RunResult {
  const state = runState(row);
  const unavailable = row.result_availability === "unavailable";
  const hasAnswer = state === "completed" && !unavailable;
  check(row.result_availability === (hasAnswer ? "available" : state === "completed" ? "unavailable" : "none"));
  const answer = hasAnswer ? savedAnswer(row.answer) : null;
  check(hasAnswer || row.answer === null);
  const reason = state === "abstained" ? string(row.reason_code) : null;
  check(reason ? reasons.includes(reason) : row.reason_code === null);
  if (state === "error" || state === "interrupted") {
    const error = record(row.error);
    string(error.code);
    string(error.message);
    string(error.correlation_id);
  } else check(row.error === null);
  return { state, answer, reason, unavailable };
}
export function savedMessage(value: unknown): SavedMessage {
  const row = record(value);
  const scope = record(row.scope);
  check(Object.keys(scope).length === 1 && scope.mode === "all_authorized" && row.graph_context === null);
  date(row.created_at);
  return { ...runResult(row), id: string(row.message_id), runId: string(row.run_id), question: string(row.question) };
}
