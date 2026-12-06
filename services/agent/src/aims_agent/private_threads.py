"""Owner-scoped conversation storage for the opt-in local draft workspace."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from .knowledge import FakeKnowledge


class ThreadError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


GENERAL_CHAT_MODE = "general_chat"
GENERAL_CHAT_BUNDLE = "general-chat-no-retrieval"
GENERAL_CHAT_GENERATION = "general-chat-v1"
MAX_GENERAL_REPLY_CHARS = 8000


def trim_message_text(text: str) -> str:
    # Browsers also trim an edge byte-order mark.
    return re.sub(r"^[\s\ufeff]+|[\s\ufeff]+\Z", "", text)


def decode_stored_answer(value):
    if value is None:
        return None
    try:
        return json.loads(value)
    except (ValueError, RecursionError):
        return None


def is_general_chat_answer(answer):
    if not isinstance(answer, dict):
        return False
    parts = answer.get("parts")
    answer_id = answer.get("answer_id")
    return (
        answer.get("mode") == GENERAL_CHAT_MODE
        and answer.get("bundle_id") == GENERAL_CHAT_BUNDLE
        and answer.get("generation") == GENERAL_CHAT_GENERATION
        and isinstance(answer_id, str) and answer_id.startswith("chat-") and len(answer_id) > len("chat-")
        and answer.get("claims") == []
        and answer.get("citations") == []
        and isinstance(parts, list) and len(parts) == 1 and isinstance(parts[0], str)
        and 0 < len(parts[0]) <= MAX_GENERAL_REPLY_CHARS and bool(trim_message_text(parts[0]))
    )


def empty_view(draft: str = "") -> dict:
    return {
        "selected_evidence": None, "draft": draft, "next_question_scope": {"mode": "all_authorized"},
        "graph": {"dataset_id": None, "generation": None, "query": "", "relation_types": [],
                  "selection": None, "expanded_node_ids": [], "viewport": {"zoom": 1, "pan": {"x": 0, "y": 0}}},
        "navigation": {"project_id": None, "open_facet_ids": [], "selected_facet_id": None, "stage": "overview"},
        "panel": "answer", "scroll_anchor": None, "return_point": None,
    }


def _metadata(row):
    return {key: row[key] for key in ("thread_id", "title", "status", "metadata_revision", "view_revision",
                                      "created_at", "updated_at")}


def _owned(db, owner, thread_id):
    row = db.execute("SELECT * FROM private_threads WHERE owner=? AND thread_id=?", (owner, thread_id)).fetchone()
    if row is None:
        raise ThreadError(404, "resource_unavailable")
    return row


def _check_revision(row, field, match):
    if match is None:
        raise ThreadError(428, "precondition_required")
    if match != f'"{row[field]}"':
        raise ThreadError(412, field + "_conflict")


class ThreadStore:
    def __init__(self, path: Path, *, source_revision=None):
        self.path = path
        # A changed fixture invalidates old quotations until they can be resolved again.
        self.source_revision = source_revision or FakeKnowledge().source_revision()
        with self.transaction(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS private_threads (
                       thread_id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL,
                       metadata_revision TEXT NOT NULL, view_revision TEXT NOT NULL, messages_revision TEXT NOT NULL,
                       created_at TEXT NOT NULL, updated_at TEXT NOT NULL, draft TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS thread_list ON private_threads(owner,status,updated_at DESC,thread_id)")
            db.execute("CREATE TABLE IF NOT EXISTS thread_collections(owner TEXT PRIMARY KEY, revision TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS private_runs (
                run_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES private_threads ON DELETE CASCADE,
                request_id TEXT NOT NULL, question TEXT NOT NULL,
                scope_mode TEXT NOT NULL DEFAULT 'all_authorized' CHECK(scope_mode='all_authorized'),
                state TEXT NOT NULL, save_state TEXT NOT NULL,
                answer TEXT, reason TEXT, error TEXT, source_revision TEXT NOT NULL, seq INTEGER NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(thread_id, request_id))""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS active_thread_run
                       ON private_runs(thread_id) WHERE save_state='pending'""")
            db.execute("CREATE INDEX IF NOT EXISTS run_history ON private_runs(thread_id,created_at,run_id)")

    @contextmanager
    def transaction(self, *, write=False):
        try:
            with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        except sqlite3.Error:
            raise ThreadError(503, "persistence_unavailable") from None

    @staticmethod
    def _touch(db, owner):
        db.execute("""INSERT INTO thread_collections VALUES (?,?) ON CONFLICT(owner)
                   DO UPDATE SET revision=excluded.revision""", (owner, uuid4().hex))

    def create(self, owner, title):
        thread_id = uuid4().hex
        now = datetime.now(timezone.utc).isoformat()
        with self.transaction(write=True) as db:
            db.execute("INSERT INTO private_threads VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (thread_id, owner, title, "active", uuid4().hex, uuid4().hex, uuid4().hex, now, now, ""))
            self._touch(db, owner)
            return _metadata(_owned(db, owner, thread_id))

    def page(self, owner, status, limit, cursor):
        with self.transaction() as db:
            stamp = db.execute("SELECT revision FROM thread_collections WHERE owner=?", (owner,)).fetchone()
            revision = stamp[0] if stamp else ""
            offset = 0
            if cursor is not None:
                prefix = f"{revision}.{status}."
                digits = cursor.removeprefix(prefix)
                if not revision or not cursor.startswith(prefix) or not digits.isascii() or not digits.isdecimal() or len(digits) > 15:
                    raise ThreadError(409, "cursor_expired")
                offset = int(digits)
            rows = db.execute("""SELECT thread_id,title,status,metadata_revision,view_revision,created_at,updated_at
                              FROM private_threads WHERE owner=? AND status=?
                              ORDER BY updated_at DESC,thread_id ASC LIMIT ? OFFSET ?""",
                              (owner, status, limit + 1, offset)).fetchall()
            more = len(rows) > limit
            return {"items": [{**_metadata(row), "active_run": self.active_run(db, row["thread_id"])} for row in rows[:limit]],
                    "next_cursor": f"{revision}.{status}.{offset + limit}" if more else None,
                    "completeness": "partial" if more else "complete"}

    @staticmethod
    def active_run(db, thread_id):
        row = db.execute("""SELECT run_id,state,save_state,updated_at FROM private_runs
                            WHERE thread_id=? AND save_state='pending'""", (thread_id,)).fetchone()
        return dict(row) if row else None

    def result(self, row):
        answer = decode_stored_answer(row["answer"])
        available = isinstance(answer, dict) and (
            (answer.get("mode") is None and row["source_revision"] == self.source_revision)
            or (row["state"] == "completed" and row["save_state"] == "saved" and is_general_chat_answer(answer))
        )
        availability = "none"
        if row["answer"] is not None:
            availability = "available" if available else "unavailable"
        error = row["error"]
        return {"state": row["state"], "save_state": row["save_state"],
                "answer": answer if available else None,
                "result_availability": availability, "reason_code": row["reason"],
                "error": {"code": error, "message": error, "correlation_id": row["run_id"]} if error else None}

    def snapshot(self, owner, thread_id, limit=20, cursor=None):
        with self.transaction() as db:
            row = _owned(db, owner, thread_id)
            prefix = f'{thread_id}.{row["messages_revision"]}.{self.source_revision}.'
            offset = 0
            if cursor is not None:
                digits = cursor.removeprefix(prefix)
                if not cursor.startswith(prefix) or not digits.isascii() or not digits.isdecimal() or len(digits) > 15:
                    raise ThreadError(409, "cursor_expired")
                offset = int(digits)
            runs = db.execute("""SELECT * FROM private_runs WHERE thread_id=?
                              ORDER BY created_at,run_id LIMIT ? OFFSET ?""", (thread_id, limit + 1, offset)).fetchall()
            messages = [{**self.result(run), "message_id": run["run_id"], "run_id": run["run_id"],
                         "question": run["question"], "scope": {"mode": run["scope_mode"]}, "graph_context": None,
                         "created_at": run["created_at"]} for run in runs[:limit]]
            more = len(runs) > limit
            return {**_metadata(row), "active_run": self.active_run(db, thread_id), "view_state_included": cursor is None,
                    "view_state": empty_view(row["draft"]) if cursor is None else None,
                    "messages_revision": row["messages_revision"], "messages": messages,
                    "next_cursor": f"{prefix}{offset + limit}" if more else None,
                    "completeness": "partial" if more else "complete"}

    def edit(self, owner, thread_id, match, changes):
        with self.transaction(write=True) as db:
            row = _owned(db, owner, thread_id)
            _check_revision(row, "metadata_revision", match)
            if changes is None:
                db.execute("DELETE FROM private_threads WHERE thread_id=? AND owner=?", (thread_id, owner))
                self._touch(db, owner)
                return None
            db.execute("""UPDATE private_threads SET title=?, status=?, metadata_revision=?, updated_at=?
                       WHERE thread_id=? AND owner=?""",
                       (changes.get("title", row["title"]), changes.get("status", row["status"]), uuid4().hex,
                        datetime.now(timezone.utc).isoformat(), thread_id, owner))
            self._touch(db, owner)
            return _metadata(_owned(db, owner, thread_id))

    def save(self, owner, thread_id, match, draft):
        with self.transaction(write=True) as db:
            row = _owned(db, owner, thread_id)
            if row["status"] == "archived":
                raise ThreadError(409, "conversation_archived")
            _check_revision(row, "view_revision", match)
            revision = uuid4().hex
            now = datetime.now(timezone.utc).isoformat()
            db.execute("UPDATE private_threads SET draft=?, view_revision=?, updated_at=? WHERE thread_id=? AND owner=?",
                       (draft, revision, now, thread_id, owner))
            self._touch(db, owner)
            return {"thread_id": thread_id, "view_revision": revision, "saved_at": now}
