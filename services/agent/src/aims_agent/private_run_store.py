"""Transactions for the local product run profile. Scope is fixed to all fixture data."""
from datetime import datetime, timezone
import json
from uuid import uuid4

from .private_threads import (
    GENERAL_CHAT_GENERATION, ThreadError, ThreadStore, _check_revision, _owned,
    is_general_chat_answer, trim_message_text as normalize_question,
)

PRODUCT_PROTOCOL = "aims.product.draft.v0"


def now():
    return datetime.now(timezone.utc).isoformat()


def handle(row):
    return {"protocol_version": PRODUCT_PROTOCOL, "run_id": row["run_id"], "thread_id": row["thread_id"],
            "state": row["state"], "save_state": row["save_state"], "snapshot_seq": row["seq"]}


def owned_run(db, owner, run_id):
    row = db.execute("""SELECT r.* FROM private_runs r JOIN private_threads t ON t.thread_id=r.thread_id
                        WHERE r.run_id=? AND t.owner=?""", (run_id, owner)).fetchone()
    if row is None:
        raise ThreadError(404, "resource_unavailable")
    return row


class RunStore(ThreadStore):
    def messages_changed(self, db, thread_id, owner, timestamp):
        db.execute("UPDATE private_threads SET messages_revision=?,updated_at=? WHERE thread_id=?",
                   (uuid4().hex, timestamp, thread_id))
        self._touch(db, owner)

    def accept(self, owner, thread_id, request_id, question, draft_match=None):
        with self.transaction(write=True) as db:
            thread = _owned(db, owner, thread_id)
            previous = db.execute("SELECT * FROM private_runs WHERE thread_id=? AND request_id=?",
                                  (thread_id, request_id)).fetchone()
            if previous:
                if previous["question"] != question:
                    raise ThreadError(409, "request_conflict")
                return handle(previous), False
            if thread["status"] == "archived":
                raise ThreadError(409, "conversation_archived")
            if draft_match is not None:
                _check_revision(thread, "view_revision", draft_match)
                if normalize_question(thread["draft"]) != question:
                    raise ThreadError(412, "view_revision_conflict")
            if self.active_run(db, thread_id):
                raise ThreadError(409, "run_in_progress")
            count = db.execute("SELECT COUNT(*) FROM private_runs WHERE save_state='pending'").fetchone()[0]
            if count >= 16:
                raise ThreadError(429, "run_limit")
            run_id = uuid4().hex
            timestamp = now()
            db.execute("""INSERT INTO private_runs(run_id,thread_id,request_id,question,state,save_state,
                          source_revision,seq,created_at,updated_at) VALUES (?,?,?,?,'accepted','pending',?,0,?,?)""",
                       (run_id, thread_id, request_id, question, self.source_revision, timestamp, timestamp))
            # The editor can consume its saved draft atomically with admission. A replay never consumes it again.
            if draft_match is not None:
                db.execute("UPDATE private_threads SET draft='',view_revision=? WHERE thread_id=?",
                           (uuid4().hex, thread_id))
            self.messages_changed(db, thread_id, owner, timestamp)
            return handle(owned_run(db, owner, run_id)), True

    def status(self, owner, run_id):
        with self.transaction() as db:
            row = owned_run(db, owner, run_id)
            result = self.result(row)
            terminal = row["save_state"] != "pending"
            noop = None
            if result["answer"]:
                answer = result["answer"]
                # On the product wire the graph stays under manual navigation until the user selects a citation.
                noop = {"fallback": "preserve_view", "reason_code": "manual_navigation",
                        "bundle_id": answer["bundle_id"], "generation": answer["generation"]}
            elif row["reason"]:
                noop = {"fallback": "preserve_view", "reason_code": row["reason"], "bundle_id": None, "generation": None}
            return {**handle(row), **result, "graph_noop": noop, "stream_phase": "terminal" if terminal else "accepted"}

    def cancel(self, owner, run_id):
        with self.transaction(write=True) as db:
            row = owned_run(db, owner, run_id)
            if row["save_state"] != "pending":
                return "already_terminal"
            if row["state"] != "cancelling":
                timestamp = now()
                db.execute("UPDATE private_runs SET state='cancelling',seq=seq+1,updated_at=? WHERE run_id=?",
                           (timestamp, run_id))
                self.messages_changed(db, row["thread_id"], owner, timestamp)
            return "cancel_requested"

    def finish(self, owner, run_id, state, *, answer=None, reason=None, error=None, save_state="saved"):
        with self.transaction(write=True) as db:
            row = owned_run(db, owner, run_id)
            if row["save_state"] != "pending":
                return
            if row["state"] == "cancelling" and save_state != "failed":
                state = "cancelled"
                answer = reason = error = None
            source_revision = row["source_revision"]
            if state == "completed" and save_state == "saved" and is_general_chat_answer(answer):
                # Older servers must hide the unsupported answer without hiding the conversation.
                source_revision = GENERAL_CHAT_GENERATION
            timestamp = now()
            db.execute("""UPDATE private_runs SET state=?, save_state=?, answer=?, reason=?, error=?,
                          source_revision=?,seq=seq+1,updated_at=? WHERE run_id=?""",
                       (state, save_state, json.dumps(answer, ensure_ascii=False) if answer else None,
                        reason, error, source_revision, timestamp, run_id))
            self.messages_changed(db, row["thread_id"], owner, timestamp)

    def recover(self):
        # The server holds an exclusive worker lease before recovery. No live writer can be interrupted here.
        with self.transaction(write=True) as db:
            pending = db.execute("""SELECT DISTINCT t.thread_id,t.owner FROM private_threads t
                JOIN private_runs r ON t.thread_id=r.thread_id WHERE r.save_state='pending'""").fetchall()
            timestamp = now()
            db.execute("""UPDATE private_runs SET state='interrupted',save_state='saved',error='interrupted',
                          seq=seq+1,updated_at=? WHERE save_state='pending'""", (timestamp,))
            for thread in pending:
                self.messages_changed(db, thread["thread_id"], thread["owner"], timestamp)
