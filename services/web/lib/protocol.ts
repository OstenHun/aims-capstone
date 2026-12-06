import { notionPageId } from "./notion";
import { type Frame, StreamError } from "./sse";

export const PROTOCOL = "aims.agent.synthetic.v0";
export const RETRIEVAL_PROTOCOL = "aims.agent.retrieval.v1";
export const THREAD = "synthetic-thread";
export type Citation = { evidence_id: string; source_id: string; source_version: string; locator: { block_id: string; start: number; end: number } };
export type Refs = { answer_id: string; bundle_id: string; generation: string };
export type Answer = Refs & { claims: { part_index: number; evidence_ids: string[] }[]; citations: Citation[] };
type Reason = "no_evidence" | "conflicting_evidence" | "partial_result_not_approved";
export type RelatedDocument = { source_id: string; title: string };
export type Payloads = {
  "run.started": Record<string, never>;
  "retrieval.notice": { status: "needs_clarification" | "no_match" | "no_results"; clarification_question: string | null;
    related?: RelatedDocument[] };
  "graph.noop": { reason_code: Reason | "no_graph_context"; fallback: "preserve_view"; bundle_id: string | null; generation: string | null };
  "answer.started": Answer;
  "answer.delta": Refs & { part_index: number; text: string };
  "answer.completed": Refs & { part_count: number };
  "result.invalidated": { reason_code: "result_unavailable" };
  "run.completed": { outcome: "answered" | "abstained"; reason_code: Reason | null };
  "run.error": { code: string; retryable: boolean };
  "run.cancelled": Record<string, never>;
};
export type WireEvent = { [K in keyof Payloads]: { type: K; payload: Payloads[K]; seq: number; run_id: string } }[keyof Payloads];

export function requireValid(value: unknown): asserts value {
  if (!value) throw new StreamError();
}
function object(value: unknown, keys: string): Record<string, unknown> {
  requireValid(value && typeof value === "object" && !Array.isArray(value));
  const record = value as Record<string, unknown>;
  const expected = keys ? keys.split(" ") : [];
  requireValid(Object.keys(record).length === expected.length && expected.every(key => Object.hasOwn(record, key)));
  return record;
}
export function identifier(value: unknown): asserts value is string {
  requireValid(typeof value === "string" && /^[a-zA-Z0-9_.:-]{1,100}$/.test(value));
}
function integer(value: unknown, min = 0, max = Number.MAX_SAFE_INTEGER) {
  requireValid(typeof value === "number" && Number.isSafeInteger(value) && value >= min && value <= max);
}
function choice(value: unknown, allowed: readonly unknown[]) { requireValid(allowed.includes(value)); }
function items(value: unknown, most = 4): unknown[] { requireValid(Array.isArray(value) && value.length >= 1 && value.length <= most); return value; }
function refs(p: Record<string, unknown>) { identifier(p.answer_id); identifier(p.bundle_id); identifier(p.generation); }
const reasons = ["no_evidence", "conflicting_evidence", "partial_result_not_approved"];

/** Mirrors serialized models.py fields. Unknown keys/types fail closed. */
export function parseEvent(frame: Frame, runId: string, protocol: typeof PROTOCOL | typeof RETRIEVAL_PROTOCOL = PROTOCOL): WireEvent {
  let json: unknown;
  try { json = JSON.parse(frame.data); } catch { throw new StreamError(); }
  const e = object(json, "protocol_version run_id seq type timestamp payload");
  requireValid(e.protocol_version === protocol && e.run_id === runId && e.type === frame.event);
  identifier(e.run_id);
  integer(e.seq, 1, 64);
  requireValid(frame.id === String(e.seq));
  requireValid(typeof e.timestamp === "string" && /^\d{4}-\d\d-\d\dT.*(?:Z|[+-]\d\d:\d\d)$/.test(e.timestamp) && Number.isFinite(Date.parse(e.timestamp)));
  const keys = {
    "run.started": "", "run.cancelled": "",
    "retrieval.notice": "status clarification_question",
    "graph.noop": "reason_code fallback bundle_id generation",
    "answer.started": "answer_id bundle_id generation claims citations",
    "answer.delta": "answer_id bundle_id generation part_index text",
    "answer.completed": "answer_id bundle_id generation part_count",
    "run.completed": "outcome reason_code", "run.error": "code retryable",
    "result.invalidated": "reason_code",
  };
  requireValid(typeof e.type === "string" && Object.hasOwn(keys, e.type));
  const type = e.type as keyof Payloads;
  // A notice may add nearby documents; without them it keeps its original shape.
  const optional = type === "retrieval.notice" && e.payload && typeof e.payload === "object"
    && Object.hasOwn(e.payload, "related") ? " related" : "";
  const p = object(e.payload, keys[type] + optional);
  switch (type) {
    case "retrieval.notice":
      requireValid(protocol === RETRIEVAL_PROTOCOL);
      choice(p.status, ["needs_clarification", "no_match", "no_results"]);
      requireValid(p.status === "needs_clarification"
        ? typeof p.clarification_question === "string" && p.clarification_question.trim().length > 0 && Array.from(p.clarification_question).length <= 1000
        : p.clarification_question === null);
      // Documents near an unanswered question, offered so the reader can look further themselves.
      requireValid(p.related === undefined || (Array.isArray(p.related) && p.related.length >= 1 && p.related.length <= 3));
      for (const item of (p.related ?? []) as unknown[]) {
        const document = object(item, "source_id title");
        identifier(document.source_id);
        requireValid(notionPageId(document.source_id) !== undefined);
        requireValid(typeof document.title === "string" && document.title.trim().length > 0 && Array.from(document.title).length <= 100);
      }
      break;
    case "graph.noop":
      choice(p.reason_code, ["no_graph_context", ...reasons]);
      requireValid(p.fallback === "preserve_view");
      if (p.bundle_id !== null) identifier(p.bundle_id);
      if (p.generation !== null) identifier(p.generation);
      break;
    case "answer.started":
      refs(p);
      items(p.claims, 8).forEach(value => {
        const c = object(value, "part_index evidence_ids");
        integer(c.part_index, 0, 7);
        items(c.evidence_ids).forEach(identifier);
        requireValid(new Set(c.evidence_ids as string[]).size === (c.evidence_ids as string[]).length);
      });
      items(p.citations, 8).forEach(value => {
        const c = object(value, "evidence_id source_id source_version locator");
        identifier(c.evidence_id); identifier(c.source_id); identifier(c.source_version);
        const l = object(c.locator, "block_id start end");
        identifier(l.block_id); integer(l.start); integer(l.end, 1);
        requireValid((l.end as number) > (l.start as number));
      });
      break;
    case "answer.delta":
      refs(p); integer(p.part_index, 0, 7);
      requireValid(typeof p.text === "string" && Array.from(p.text).length > 0 && Array.from(p.text).length <= 2100);
      break;
    // A list answer has one line per document, up to eight.
    case "answer.completed": refs(p); integer(p.part_count, 1, 8); break;
    case "run.completed": choice(p.outcome, ["answered", "abstained"]); choice(p.reason_code, [null, ...reasons]); break;
    case "result.invalidated": requireValid(p.reason_code === "result_unavailable"); break;
    case "run.error":
      choice(p.code, ["denied_or_unavailable", "invalid_generation", "invalid_provenance", "timeout", "budget_exceeded", "dependency_unavailable", "invalid_model_output"]);
      requireValid(typeof p.retryable === "boolean");
  }
  return e as unknown as WireEvent;
}

export function validateCancel(value: unknown, runId: string, status: number) {
  const p = object(value, "run_id scope state");
  requireValid(p.run_id === runId && p.scope === "run");
  requireValid((status === 202 && p.state === "cancel_requested") || (status === 200 && p.state === "already_terminal"));
}
