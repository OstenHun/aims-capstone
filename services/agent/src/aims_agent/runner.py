"""One bounded lookup, source verification, exact quotations, and ordered SSE."""
import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from .answers import AnswerEvidence, AnswerGateway, AnswerInput, GatewayFailure, selected_evidence
from .conversations import Turn
from .graph import GraphPort, GraphSnapshot
from .knowledge import AuthContext, KnowledgeFailure, KnowledgePort
from .member_retrieval import GENERATED, LISTING, SINGLE_EXCERPT, _blocking_call, is_listing, is_vague, member_evidence
from .models import (
    AnswerCompleted, AnswerDelta, AnswerStarted, Cancelled, Citation, Claim,
    Completed, Error, Event, EvidenceBundle, GraphNoop, Identifier, Invalidated, Model,
    RETRIEVAL_PROTOCOL, RelatedDocument, RetrievalNotice, RunRequest, Source, Started,
)
from .provider_tasks import ProviderTasks
from .retrieval import Result, RetrievalIndex

_RUN_ID_ADAPTER = TypeAdapter(Identifier)
# Search queries are optional: waiting for them never takes the time the search and answer need.
REWRITE_SECONDS = 8.0


@dataclass(frozen=True)
class RunBudget:
    timeout_seconds: float = 2.0
    max_calls: int = 5
    max_excerpt_chars: int = 4000

    def __post_init__(self):
        if not 0 < self.timeout_seconds <= 30:
            raise ValueError("timeout_seconds must be greater than 0 and at most 30")
        # A generated member answer reads one search and checks each of four excerpts twice.
        if not 1 <= self.max_calls <= 9:
            raise ValueError("max_calls must be between 1 and 9")
        if not 1 <= self.max_excerpt_chars <= 8000:
            raise ValueError("max_excerpt_chars must be between 1 and 8000")


@dataclass(frozen=True)
class MemberReply:
    """What a member's answer publishes, and the excerpt groups it was made from."""
    evidence: list
    citations: list[Citation]
    texts: list[str]
    claims: list[Claim] | None


class RunFailure(Exception):
    def __init__(self, code: str):
        self.code = code


async def _await_provider(
    provider_task: asyncio.Task,
    cancel: asyncio.Event,
    deadline: float,
    provider_tasks: ProviderTasks,
):
    cancel_signal_task = asyncio.create_task(cancel.wait())
    try:
        done, _ = await asyncio.wait(
            (provider_task, cancel_signal_task),
            timeout=max(0, deadline - asyncio.get_running_loop().time()),
            return_when=asyncio.FIRST_COMPLETED,
        )
        if cancel.is_set():
            raise RunFailure("cancelled")
        if provider_task not in done:
            raise RunFailure("timeout")
        # 공급자만 취소된 경우에는 호출자 취소로 전파하지 않고 조회 실패로 끝낸다.
        if provider_task.cancelled():
            raise KnowledgeFailure()
        return provider_task.result()
    finally:
        cancel_signal_task.cancel()
        try:
            await provider_tasks.cancel_and_wait([provider_task])
        finally:
            # 내부 Event.wait()는 즉시 취소할 수 있다. 이 보조 task도 남기지 않는다.
            await asyncio.gather(cancel_signal_task, return_exceptions=True)


async def run_agent(
    request: RunRequest,
    identity: AuthContext,
    knowledge: KnowledgePort,
    *,
    provider_tasks: ProviderTasks,
    graph: GraphPort | None = None,
    gateway: AnswerGateway | None = None,
    run_id: str | None = None,
    cancel: asyncio.Event | None = None,
    budget: RunBudget | None = None,
    retrieval: RetrievalIndex | None = None,
    turn: Turn | None = None, member_store=None, answerer=None,
) -> AsyncIterator[Event]:
    """Yield experimental events; identity is supplied by the caller, never JSON.

    The caller owns provider_tasks across runs and closes it at application shutdown.
    Cancellation waits only for its cleanup grace; unfinished work stays tracked.
    The HTTP adapter must check identity before starting SSE and handle writes.
    An injected gateway selects evidence once after source verification. Its client
    belongs to the caller; model work shares the run deadline and task owner.

    run_id is an optional server-created ID, not a field in the user request.
    When omitted, a fresh ID is generated as before. An invalid ID raises
    ValidationError on the first iteration, before any event or provider call.
    """
    if run_id is None:
        run_id = f"run-{uuid4().hex}"
    else:
        # 잘못된 서버 ID는 실행 오류 이벤트로 바꾸지 않고 호출자에게 돌려준다.
        run_id = _RUN_ID_ADAPTER.validate_python(run_id, strict=True)
    budget = budget if budget is not None else RunBudget()
    seq = 0
    cancel = cancel if cancel is not None else asyncio.Event()
    deadline = asyncio.get_running_loop().time() + budget.timeout_seconds
    calls = 0
    published = False
    policy_revision = turn.policy_revision if turn else identity.policy_revision

    def make_event(kind: str, payload: Model) -> Event:
        nonlocal seq
        seq += 1
        return Event(protocol_version=request.protocol_version, run_id=run_id, seq=seq, type=kind,
                     timestamp=datetime.now(timezone.utc).isoformat(),
                     payload=payload.model_dump())

    def check_run_active():
        if cancel.is_set():
            raise RunFailure("cancelled")
        allowed = (turn.authorized() if turn else
                   identity.allows(request.thread_id) and identity.policy_revision == policy_revision)
        if not allowed:
            raise RunFailure("denied_or_unavailable")
        if asyncio.get_running_loop().time() >= deadline:
            raise RunFailure("timeout")

    async def call_provider(method, *args):
        check_run_active()
        provider_task = provider_tasks.start(method, *args)
        try:
            result = await _await_provider(provider_task, cancel, deadline, provider_tasks)
        except Exception:
            # 공급자가 철회를 감지해 실패한 경우에도 현재 실행 조건을 우선한다.
            check_run_active()
            raise
        check_run_active()
        return result

    async def call_knowledge(method, *args):
        nonlocal calls
        check_run_active()
        if calls >= budget.max_calls:
            raise RunFailure("budget_exceeded")
        calls += 1
        return await call_provider(method, *args)

    async def related(pages):
        """Up to three nearby documents a member can open when there is no answer."""
        if not pages or not hasattr(graph, "titles"):
            return []
        try:
            found = await call_provider(graph.titles, identity, tuple(pages)[:3])
        except (KnowledgeFailure, RunFailure) as exc:
            if isinstance(exc, RunFailure) and exc.code in ("cancelled", "denied_or_unavailable"):
                raise
            return []  # the "not found" notice matters more than the suggestions
        return [RelatedDocument(source_id="notion:" + page, title=title[:100]) for page, title in found]

    def abstain(notice):
        """Say there is no answer, and why, instead of guessing one. Callers check the run is still
        active before building the notice."""
        yield make_event("retrieval.notice", notice)
        check_run_active()
        yield make_event("graph.noop", GraphNoop(reason_code="no_evidence"))
        check_run_active()
        yield make_event("run.completed", Completed(outcome="abstained", reason_code="no_evidence"))

    async def selected_pages():
        """The pages of the workspace, project or document a member selected on the map (D7), if any."""
        context = request.graph_context
        if context is None:
            return None
        if context.kind != "node":
            raise RunFailure("invalid_provenance")
        if not hasattr(graph, "scope_pages"):
            return None
        return await call_provider(graph.scope_pages, identity, context.id, context.generation, context.dataset_id)

    def within_budget(evidence):
        excerpts = [group.text for group in evidence]
        if sum(map(len, excerpts)) > budget.max_excerpt_chars:
            raise RunFailure("budget_exceeded")
        return excerpts

    def body_blocks(evidence):
        return [[block.text for block in group.blocks] for group in evidence]

    async def search_rewrites(plan):
        """Further search queries for a question gathering several records; none when the model gives
        no usable ones, so the question is still searched as asked."""
        if plan is not LISTING:
            return ()
        check_run_active()
        loop = asyncio.get_running_loop()
        task = provider_tasks.start(answerer.rewrite, request.question)
        try:
            # At most a third of the time left, so the search and the answer keep the rest.
            wait = min(REWRITE_SECONDS, (deadline - loop.time()) / 3)
            return await _await_provider(task, cancel, loop.time() + wait, provider_tasks)
        except RunFailure as exc:
            # Only the rewrite ran out of time: the question is still searched as asked.
            if exc.code != "timeout" or loop.time() >= deadline:
                raise
            return ()
        except (GatewayFailure, KnowledgeFailure):
            return ()
        finally:
            check_run_active()

    async def member_reply(result, evidence, plan, rewrites):
        """A member's answer as (notice, None) when there is none, or (None, MemberReply)."""
        excerpts = within_budget(evidence)
        if answerer is None:
            main = evidence[0].main
            return None, MemberReply(evidence, [main.citation], [main.text], None)
        conversation = turn.conversation
        asked = f"{conversation.summary} — {request.question}" if result.is_context_persist else request.question
        listing = plan is LISTING
        # The model reads only the question and the verified excerpts, within the run deadline.
        # Phrases are checked against each body block, never the title or heading line the model reads.
        sentences = await call_provider(answerer.answer, asked, excerpts, listing, body_blocks(evidence))
        if sentences is None and result.scoped:
            # The selection was searched first but cannot answer: every readable document, once.
            wider, wider_evidence = await member_evidence(member_store, turn, call_knowledge, plan, None, rewrites)
            if wider.status == "ok":
                result, evidence = wider, wider_evidence
                turn.result = result
                sentences = await call_provider(answerer.answer, asked, within_budget(evidence), listing,
                                                body_blocks(evidence))
        if sentences is None:
            # The excerpts do not answer the question. The conversation keeps what the next "그건"
            # referred to before this question.
            turn.result = Result("no_match", result.is_context_persist, ())
            nearby = await related(result.decisions)
            check_run_active()
            return RetrievalNotice(status="no_results", related=nearby), None
        from .member_answers import cite_sentences  # chat, which member_answers uses, imports this module

        cited = cite_sentences(sentences, evidence, listing)
        turn.result = Result("ok", result.is_context_persist, cited.pages, selected_node_id=cited.pages[0])
        return None, MemberReply(evidence, cited.citations, cited.texts, cited.claims)

    async def still_published(evidence):
        """Every block the answer was made from is still published and readable as it was."""
        blocks = [block.hit for group in evidence for block in group.blocks]
        if answerer is not None:
            if not await call_knowledge(_blocking_call, partial(
                    member_store.resolve_all, blocks, audience=identity.audience)):
                raise RunFailure("invalid_provenance")
            return
        if graph is not None:
            for hit in blocks:
                if await call_knowledge(_blocking_call, partial(
                        member_store.resolve, hit, audience=identity.audience)) != hit:
                    raise RunFailure("invalid_provenance")

    def publish(citations, texts, generation, bundle_id, claims=None):
        nonlocal published
        refs = dict(answer_id=f"answer-{uuid4().hex}", bundle_id=bundle_id, generation=generation)
        check_run_active()
        yield make_event("graph.noop", GraphNoop(reason_code="no_graph_context",
                                                 bundle_id=bundle_id, generation=generation))
        published = True
        check_run_active()
        yield make_event("answer.started", AnswerStarted(
            **refs, claims=claims or [Claim(part_index=i, evidence_ids=[c.evidence_id])
                                      for i, c in enumerate(citations)],
            citations=citations,
        ))
        for i, text in enumerate(texts):
            check_run_active()
            yield make_event("answer.delta", AnswerDelta(**refs, part_index=i, text=text))
        check_run_active()
        yield make_event("answer.completed", AnswerCompleted(**refs, part_count=len(texts)))
        check_run_active()
        yield make_event("run.completed", Completed(outcome="answered"))

    try:
        # 1. 실행 조건을 확인하고 하나의 근거 묶음을 조회한다.
        check_run_active()
        yield make_event("run.started", Started())
        selected_citations = None
        if request.protocol_version == RETRIEVAL_PROTOCOL:
            # A member may ask about the workspace, project or document selected on the map (D7).
            scoped = member_store is not None
            if ((retrieval is None and member_store is None) or turn is None
                    or (request.graph_context is not None and not scoped)):
                raise RunFailure("invalid_provenance")
            conversation = turn.conversation
            if member_store is not None:
                scope = await selected_pages()
                plan = SINGLE_EXCERPT
                if answerer is not None:
                    # "~가 있었어?" gathers several records; a follow-up such as "그건 왜?" never does.
                    listing = is_listing(request.question) and not is_vague(request.question)
                    plan = LISTING if listing else GENERATED
                rewrites = await search_rewrites(plan) if answerer is not None else ()
                result, verified = await member_evidence(member_store, turn, call_knowledge, plan, scope, rewrites)
            else:
                result = retrieval.route_and_retrieve(request.question, turn.context(), conversation.decisions)
            check_run_active()
            turn.result = result
            if result.status == "error":
                raise RunFailure("invalid_provenance")
            if result.status != "ok":
                nearby = await related(result.nearby) if member_store is not None and answerer is not None else []
                check_run_active()
                for event in abstain(RetrievalNotice(status=result.status, related=nearby,
                                                     clarification_question=result.clarification_question)):
                    yield event
                return
            if member_store is not None:
                notice, reply = await member_reply(result, verified, plan, rewrites)
                if notice is not None:
                    for event in abstain(notice):
                        yield event
                    return
                generation = reply.citations[0].source_version
                if graph is not None:
                    generation = (await call_provider(graph.graph_snapshot, identity)).generation
                await still_published(reply.evidence)
                bundle_id = f"bundle-{uuid4().hex}"
                for event in publish(reply.citations, reply.texts, generation, bundle_id, reply.claims):
                    yield event
                return
            topic = retrieval.topic_for(result)
            turn.topic_summary = topic.context_term
            raw = EvidenceBundle(
                bundle_id=f"bundle-{uuid4().hex}", generation=topic.source.generation,
                policy_revision=policy_revision, validity="valid", completeness="complete", evidence=[topic.evidence],
            ).model_dump()
        elif request.graph_context:
            # The consumer verifies selection independently of the search adapter.
            # One graph read shares the run deadline/task limit; max_calls bounds
            # retrieve + source reads, as before.
            if graph is None:
                raise RunFailure("invalid_provenance")
            snapshot = GraphSnapshot.model_validate(await call_provider(graph.graph_snapshot, identity))
            context = request.graph_context
            if snapshot.generation != context.generation:
                raise RunFailure("invalid_generation")
            targets = snapshot.nodes if context.kind == "node" else snapshot.edges
            if snapshot.dataset_id != context.dataset_id or not any(item.id == context.id for item in targets):
                raise RunFailure("invalid_provenance")
            selected_citations = {binding.citation.evidence_id: binding.citation for binding in snapshot.bindings
                if any(target.kind == context.kind and target.id == context.id for target in binding.targets)}
            raw = await call_knowledge(knowledge.retrieve, request.question, identity, request.graph_context)
        else:
            raw = await call_knowledge(knowledge.retrieve, request.question, identity)
        bundle = EvidenceBundle.model_validate(raw)
        if request.graph_context and bundle.generation != request.graph_context.generation:
            raise RunFailure("invalid_generation")
        if bundle.policy_revision != policy_revision:
            raise RunFailure("denied_or_unavailable")
        if len({e.evidence_id for e in bundle.evidence}) != len(bundle.evidence):
            raise RunFailure("invalid_provenance")
        if sum(len(e.excerpt) for e in bundle.evidence) > budget.max_excerpt_chars:
            raise RunFailure("budget_exceeded")
        # 2. 모든 근거의 원문을 확인한다. 하나라도 틀리면 아무 답변도 게시하지 않는다.
        for evidence in bundle.evidence:
            if evidence.generation != bundle.generation:
                raise RunFailure("invalid_generation")
            if selected_citations is not None and selected_citations.get(evidence.evidence_id) != Citation(
                evidence_id=evidence.evidence_id, source_id=evidence.source_id,
                source_version=evidence.source_version, locator=evidence.locator,
            ):
                raise RunFailure("invalid_provenance")
            source = (retrieval.resolve(evidence) if request.protocol_version == RETRIEVAL_PROTOCOL and retrieval is not None
                      else Source.model_validate(await call_knowledge(knowledge.resolve, evidence, identity)))
            if source.generation != bundle.generation:
                raise RunFailure("invalid_generation")
            if (source.source_id, source.source_version, source.block_id) != (
                evidence.source_id, evidence.source_version, evidence.locator.block_id
            ) or evidence.locator.end > len(source.text) or source.text[
                evidence.locator.start:evidence.locator.end
            ] != evidence.excerpt:
                raise RunFailure("invalid_provenance")
        # 3. 원문이 맞더라도 부분 결과·충돌·근거 없음은 답변을 보류한다.
        reason = None
        if bundle.completeness == "partial":
            reason = "partial_result_not_approved"
        elif bundle.conflicts:
            reason = "conflicting_evidence"
        elif not bundle.evidence:
            reason = "no_evidence"
        check_run_active()
        if reason:
            yield make_event("graph.noop", GraphNoop(reason_code=reason))
            check_run_active()
            yield make_event("run.completed", Completed(outcome="abstained", reason_code=reason))
            return

        # 4. 모델은 검증된 근거를 한 번 선택한다. 원문·인용·실행 권한은 바꾸지 못한다.
        evidence_to_publish = bundle.evidence
        if gateway is not None and request.protocol_version != RETRIEVAL_PROTOCOL:
            context = AnswerInput(question=request.question, evidence=tuple(
                AnswerEvidence(evidence_id=item.evidence_id, excerpt=item.excerpt)
                for item in bundle.evidence
            ))
            raw_selection = await call_provider(gateway.select, context)
            evidence_to_publish = selected_evidence(raw_selection, bundle.evidence)

        citations = [Citation(evidence_id=e.evidence_id, source_id=e.source_id,
                              source_version=e.source_version, locator=e.locator) for e in evidence_to_publish]
        texts = [f"합성 문서의 발췌: {e.excerpt}" for e in evidence_to_publish]
        for event in publish(citations, texts, bundle.generation, bundle.bundle_id):
            yield event
    except asyncio.CancelledError:
        # 연결 종료 등 호출자의 취소는 전송할 terminal을 만들지 않고 상위로 전달한다.
        raise
    except Exception as exc:
        if isinstance(exc, (RunFailure, KnowledgeFailure, GatewayFailure)):
            code = exc.code
        elif isinstance(exc, ValidationError):
            code = "invalid_provenance"
        else:
            code = "dependency_unavailable"
        if published:
            yield make_event("result.invalidated", Invalidated())
        if code == "cancelled":
            yield make_event("run.cancelled", Cancelled())
        else:
            yield make_event("run.error", Error(code=code))
