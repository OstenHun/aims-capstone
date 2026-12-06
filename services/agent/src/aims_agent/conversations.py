"""Bounded server-owned routing state for the optional synthetic conversation mode."""
from dataclasses import dataclass
from time import monotonic
from uuid import uuid4

from .knowledge import AuthContext
from .retrieval import Context, Result


@dataclass
class Conversation:
    principal: str
    touched_at: float
    decisions: tuple[str, ...] = ()
    summary: str = ""
    clarification: str = ""
    active: bool = False

    def begin(self, question: str, identity: AuthContext, policy_revision: str) -> "Turn":
        self.active = True
        self.touched_at = monotonic()
        return Turn(self, question, identity, policy_revision)


@dataclass
class Turn:
    conversation: Conversation
    question: str
    identity: AuthContext
    policy_revision: str
    result: Result | None = None
    topic_summary: str = ""
    closed: bool = False

    def context(self) -> Context:
        return Context(self.conversation.summary, self.question, self.conversation.clarification)

    def authorized(self) -> bool:
        return (self.identity.active and self.identity.principal == self.conversation.principal
                and self.identity.policy_revision == self.policy_revision)

    def close(self, *, completed: bool = False) -> None:
        if self.closed:
            return
        self.closed = True
        conversation = self.conversation
        result = self.result
        invalid_path = result is not None and result.error_code == "INVALID_PATH"
        if not self.authorized() or invalid_path:
            conversation.decisions = ()
            conversation.summary = conversation.clarification = ""
        elif completed and result is not None:
            if result.status in ("ok", "no_results"):
                conversation.decisions = result.decisions
                conversation.summary = self.topic_summary
                conversation.clarification = ""
            elif result.status == "needs_clarification":
                conversation.clarification = result.pending_question
            elif result.status == "no_match":
                conversation.clarification = ""
        conversation.active = False
        conversation.touched_at = monotonic()


class ConversationStore:
    def __init__(self, *, limit: int = 128, owner_limit: int = 16, ttl: float = 1800):
        self.limit = limit
        self.owner_limit = owner_limit
        self.ttl = ttl
        self.records: dict[str, Conversation] = {}

    def prune(self) -> None:
        now = monotonic()
        for thread_id, record in tuple(self.records.items()):
            if not record.active and now - record.touched_at >= self.ttl:
                del self.records[thread_id]

    def create(self, identity: AuthContext) -> str | None:
        self.prune()
        owned = [(thread_id, record) for thread_id, record in self.records.items()
                 if record.principal == identity.principal]
        if len(owned) >= self.owner_limit or len(self.records) >= self.limit:
            oldest = min(((record.touched_at, thread_id) for thread_id, record in owned if not record.active),
                         default=None)
            if oldest is None:
                return None
            del self.records[oldest[1]]
        thread_id = f"thread-{uuid4().hex}"
        self.records[thread_id] = Conversation(identity.principal, monotonic())
        return thread_id

    def find(self, identity: AuthContext, thread_id: str) -> Conversation | None:
        self.prune()
        record = self.records.get(thread_id)
        if identity.active and record is not None and record.principal == identity.principal:
            return record
        return None
