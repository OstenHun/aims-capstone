"""실험용 HTTP 진입점. 요청·신원·접수와 core/전송의 조립만 담당한다."""
import asyncio
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from anyio import CancelScope
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import ValidationError
from starlette.requests import ClientDisconnect

from .answers import AnswerGateway
from .http_stream import RunStreamResponse
from .conversations import ConversationStore
from .graph import GraphPort, GraphSnapshot
from .knowledge import AuthContext, FakeKnowledge, KnowledgeFailure, KnowledgePort
from .member_graph import MemberGraph
from .member_retrieval import MEMBER_POLICY
from .models import PROTOCOL, RETRIEVAL_PROTOCOL, Identifier, Model, RunRequest
from .provider_tasks import ProviderTasks
from .retrieval import RetrievalIndex
from .run_registry import RegistryFailure, RunRegistry
from .runner import RunBudget, run_agent

Authenticate = Callable[[Request], Awaitable[AuthContext | None]]
_MAX_BODY_BYTES = 8192


@dataclass(frozen=True)
class HttpLimits:
    max_active_runs: int = 16
    max_finished_runs: int = 128
    finished_ttl_seconds: float = 60
    send_timeout_seconds: float = 2
    request_timeout_seconds: float = 5
    shutdown_grace_seconds: float = 1

    def __post_init__(self):
        for value in (self.send_timeout_seconds, self.request_timeout_seconds, self.shutdown_grace_seconds):
            if not 0 < value <= 30:
                raise ValueError("HTTP timeouts must be greater than 0 and at most 30")


class CancelRequest(Model):
    scope: Literal["run"] = "run"


class NodeReport(Model):
    node_id: Identifier


async def _body(request: Request, timeout_seconds: float, *, optional: bool = False) -> bytes:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        if not optional or request.headers.get("content-type") is not None:
            raise HTTPException(415, "unsupported_media_type")
    body = bytearray()
    try:
        async with asyncio.timeout(timeout_seconds):
            async for chunk in request.stream():
                if len(body) + len(chunk) > _MAX_BODY_BYTES:
                    raise HTTPException(413, "request_too_large")
                body.extend(chunk)
    except TimeoutError:
        raise HTTPException(408, "request_timeout") from None
    except ClientDisconnect:
        raise HTTPException(400, "request_disconnected") from None
    if body and optional and not request.headers.get("content-type"):
        raise HTTPException(415, "unsupported_media_type")
    return bytes(body)


def create_app(
    *, authenticate: Authenticate | None = None, knowledge: KnowledgePort | None = None,
    gateway: AnswerGateway | None = None, budget: RunBudget | None = None,
    limits: HttpLimits | None = None,
    graph: GraphPort | None = None,
    retrieval: RetrievalIndex | None = None, member_store=None, member_answerer=None,
) -> FastAPI:
    """신원 확인은 호출자가 제공한다. 미설정이면 실행·취소 요청을 거절한다.

    주입된 knowledge/gateway 클라이언트의 수명은 호출자가 소유한다.
    member_answerer는 부원 답변을 생성하며, 앱이 종료할 때 닫는다.
    """
    if member_answerer is not None and member_store is None:
        raise ValueError("Member answers need the member store")
    if member_answerer is not None and budget is None:
        # Search and neighbouring blocks (twice when a selection holds nothing), one check before the model and one before
        # publishing; four match groups of up to 1,600 characters plus a short heading line.
        budget = RunBudget(timeout_seconds=30, max_calls=7, max_excerpt_chars=7000)
    limits = limits if limits is not None else HttpLimits()
    if retrieval is not None and member_store is not None:
        raise ValueError("Choose one retrieval backend")
    if knowledge is None and member_store is None:
        knowledge = FakeKnowledge()
        graph = graph if graph is not None else knowledge

    async def stop_runs():
        if app.state.stopping is not None:
            app.state.stopping.set()
        try:
            if getattr(app.state, "private_worker", None):
                await app.state.private_worker.stop()
            if app.state.runs is not None:
                await app.state.runs.aclose(limits.shutdown_grace_seconds)
        finally:
            if app.state.provider_tasks is not None:
                await app.state.provider_tasks.aclose()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.runs = RunRegistry(
            max_active=limits.max_active_runs, max_finished=limits.max_finished_runs,
            ttl_seconds=limits.finished_ttl_seconds,
        )
        app.state.provider_tasks = ProviderTasks()
        app.state.stopping = asyncio.Event()
        app.state.conversations = ConversationStore() if retrieval is not None or member_store is not None else None
        try:
            if getattr(app.state, "private_worker", None):
                await app.state.private_worker.start(app.state.provider_tasks)
            yield
        finally:
            with CancelScope(shield=True):
                try:
                    await stop_runs()
                finally:
                    generator = getattr(app.state, "private_generator", None)
                    try:
                        if generator is not None:
                            await generator.aclose()
                    finally:
                        if member_answerer is not None:
                            await member_answerer.aclose()

    app = FastAPI(title="AIMS experimental Agent HTTP", version="0.1.0", lifespan=lifespan)
    app.state.runs = None
    app.state.provider_tasks = None
    app.state.stopping = None
    app.state.conversations = None
    app.state.stop_runs = stop_runs

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return JSONResponse({"code": exc.detail}, status_code=exc.status_code, headers={"Cache-Control": "no-store"})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return JSONResponse({"code": "invalid_request"}, status_code=422, headers={"Cache-Control": "no-store"})

    @app.exception_handler(RegistryFailure)
    async def registry_error(request, exc):
        codes = {"run_unavailable": 404, "run_limit": 429, "server_stopping": 503, "run_id_collision": 409}
        return JSONResponse({"code": exc.code}, status_code=codes[exc.code], headers={"Cache-Control": "no-store"})

    async def identity_for(request: Request) -> AuthContext:
        if authenticate is None:
            raise HTTPException(401, "authentication_required")
        try:
            async with asyncio.timeout(limits.request_timeout_seconds):
                identity = await authenticate(request)
        except Exception:
            raise HTTPException(503, "authentication_unavailable") from None
        if not isinstance(identity, AuthContext) or not identity.active or not identity.principal:
            raise HTTPException(401, "authentication_required")
        return identity

    def registry() -> RunRegistry:
        if app.state.runs is None or app.state.runs.closed:
            raise HTTPException(503, "server_stopping")
        return app.state.runs

    @app.get("/healthz")
    async def health():
        registry()
        info = {"status": "ok", "protocol_version": PROTOCOL}
        if member_store is not None:
            # "demo" when the store holds the made-up demo records (DemoStore), so the web can say so.
            info["retrieval_backend"] = getattr(member_store, "backend", "qdrant")
        if getattr(app.state, "private_threads_enabled", False):
            info["conversation_workspace"] = "local-drafts"
            info["conversation_answer_mode"] = app.state.private_worker.answer_mode
        return JSONResponse(info, headers={"Cache-Control": "no-store"})

    def may_read_graph(identity: AuthContext, thread_id: str) -> bool:
        if member_store is not None:
            return identity.active and identity.policy_revision == MEMBER_POLICY and thread_id == "aims-member-map"
        return identity.allows(thread_id)

    @app.get("/experimental/graph")
    async def graph_snapshot(request: Request, thread_id: str,
                             document_query: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
                             project_query: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
                             document_id: UUID | None = None, source_version: Identifier | None = None,
                             document_cursor: UUID | None = None, expand: Identifier | None = None,
                             facet_source: Identifier | None = None):
        identity = await identity_for(request)
        if not may_read_graph(identity, thread_id):
            raise HTTPException(404, "graph_unavailable")
        registry()
        if graph is None:
            raise HTTPException(503, "graph_unavailable")
        provider = graph.graph_snapshot
        graph_args = (identity,)
        scoped = any(value is not None for value in (document_query, project_query, document_id, source_version,
                                                       document_cursor, expand, facet_source))
        if scoped:
            if member_store is None or not isinstance(graph, MemberGraph):
                raise HTTPException(404, "graph_unavailable")
            query = document_query.strip() if document_query is not None else None
            project_term = project_query.strip() if project_query is not None else None
            # One view at a time: search by name or title, expand a map node, or open a document.
            views = [value for value in (query, project_term, document_id, expand) if value is not None]
            if ("" in views or len(views) > 1
                    or ((source_version is not None or facet_source is not None) and document_id is None)
                    or (document_cursor is not None and query is None and expand is None)):
                raise HTTPException(422, "invalid_request")
            provider = graph.graph_page
            graph_args = (identity, query, str(document_id) if document_id is not None else None,
                          source_version, str(document_cursor) if document_cursor is not None else None,
                          expand, facet_source, project_term)
        policy = identity.policy_revision
        provider_task = None
        disconnect_task = None
        stopping_task = None

        async def disconnected():
            while (await request.receive())["type"] != "http.disconnect":
                pass

        try:
            provider_task = app.state.provider_tasks.start(provider, *graph_args)
            disconnect_task = asyncio.create_task(disconnected())
            stopping_task = asyncio.create_task(app.state.stopping.wait())
            done, _ = await asyncio.wait((provider_task, disconnect_task, stopping_task),
                timeout=limits.request_timeout_seconds, return_when=asyncio.FIRST_COMPLETED)
            if disconnect_task in done or stopping_task in done or provider_task not in done or provider_task.cancelled():
                raise HTTPException(503, "graph_unavailable")
            raw = provider_task.result()
            raw_snapshot, cursor = raw if scoped else (raw, None)
            snapshot = GraphSnapshot.model_validate(raw_snapshot)
            headers = {"Cache-Control": "no-store"}
            if facet_source is not None:
                headers["X-AIMS-Graph-Facet-Source"] = facet_source
            if project_query is not None:
                headers["X-AIMS-Graph-Project-Search"] = cursor or "complete"
            elif cursor is not None:
                headers["X-AIMS-Graph-Next-Document"] = str(UUID(cursor))
            # Enforce the same serialized-byte bound as the browser before sending.
            response = JSONResponse(snapshot.model_dump(), headers=headers)
            if len(response.body) > 131072:
                raise HTTPException(503, "graph_unavailable")
        except Exception:
            raise HTTPException(503, "graph_unavailable") from None
        finally:
            signals = [task for task in (disconnect_task, stopping_task) if task is not None]
            for task in signals:
                task.cancel()
            with CancelScope(shield=True):
                try:
                    if provider_task is not None:
                        await app.state.provider_tasks.cancel_and_wait([provider_task])
                finally:
                    await asyncio.gather(*signals, return_exceptions=True)
        if not may_read_graph(identity, thread_id) or identity.policy_revision != policy:
            raise HTTPException(404, "graph_unavailable")
        registry()
        return response

    reporting = asyncio.Semaphore(4)

    @app.post("/experimental/graph/reports", status_code=201)
    async def report_node(request: Request, thread_id: str):
        """A reader says a project facet node is wrong. The next weekly run rebuilds it."""
        identity = await identity_for(request)
        if not may_read_graph(identity, thread_id) or not isinstance(graph, MemberGraph) or graph.reports is None:
            raise HTTPException(404, "report_unavailable")
        body = await _body(request, limits.request_timeout_seconds)
        try:
            report = NodeReport.model_validate_json(body)
        except ValidationError:
            raise HTTPException(422, "invalid_request") from None
        registry()
        if reporting.locked():
            raise HTTPException(429, "report_limit")
        try:
            # A few reports at a time: each reads the reader's library before its one write.
            async with reporting, asyncio.timeout(limits.request_timeout_seconds):
                state = await graph.report(identity, report.node_id)
        except KnowledgeFailure:
            raise HTTPException(404, "report_unavailable") from None
        except Exception:
            raise HTTPException(503, "report_unavailable") from None
        if state == "stale":
            # The reader saw a version the weekly run has since replaced; they reopen the project first.
            raise HTTPException(409, "report_stale")
        return JSONResponse({"node_id": report.node_id, "state": state}, status_code=201,
                            headers={"Cache-Control": "no-store"})

    @app.post("/experimental/agent/conversations", status_code=201)
    async def create_conversation(request: Request):
        identity = await identity_for(request)
        registry()
        store = app.state.conversations
        if store is None:
            raise HTTPException(404, "retrieval_unavailable")
        thread_id = store.create(identity)
        if thread_id is None:
            raise HTTPException(429, "conversation_limit")
        return JSONResponse({"thread_id": thread_id}, status_code=201, headers={"Cache-Control": "no-store"})

    @app.post("/experimental/agent/runs", response_class=StreamingResponse,
              responses={200: {"content": {"text/event-stream": {}}}},
              openapi_extra={"requestBody": {"required": True, "content": {
                  "application/json": {"schema": RunRequest.model_json_schema()},
              }}})
    async def start_run(request: Request) -> Response:
        identity = await identity_for(request)
        if request.headers.get("last-event-id") is not None:
            raise HTTPException(409, "replay_not_supported")
        body = await _body(request, limits.request_timeout_seconds)
        try:
            run_request = RunRequest.model_validate_json(body)
        except ValidationError:
            raise HTTPException(422, "invalid_request") from None
        runs = registry()
        turn = None
        if run_request.protocol_version == RETRIEVAL_PROTOCOL:
            store = app.state.conversations
            # Members may scope a question to what they selected on the map.
            scoped = member_store is not None
            if store is None or (run_request.graph_context is not None and not scoped):
                raise HTTPException(422, "invalid_request")
            conversation = store.find(identity, run_request.thread_id)
            if conversation is None:
                raise HTTPException(404, "run_unavailable")
            if conversation.active:
                raise HTTPException(409, "conversation_busy")
            record = runs.register(identity, run_request.thread_id, authorize=lambda thread: store.find(identity, thread) is conversation)
            policy = MEMBER_POLICY if member_store is not None else retrieval.policy_revision
            turn = conversation.begin(run_request.question, identity, policy)
        else:
            if member_store is not None or not identity.allows(run_request.thread_id):
                raise HTTPException(404, "run_unavailable")
            record = runs.register(identity, run_request.thread_id)
        events = run_agent(
            run_request, identity, knowledge, provider_tasks=app.state.provider_tasks,
            graph=graph, gateway=gateway, budget=budget, run_id=record.run_id, cancel=record.cancel,
            retrieval=retrieval, turn=turn, member_store=member_store, answerer=member_answerer,
        )
        return RunStreamResponse(events, record, runs, send_timeout=limits.send_timeout_seconds, turn=turn)

    @app.post("/experimental/agent/runs/{run_id}/cancel",
              responses={202: {"description": "Cancellation requested"}, 200: {"description": "Run already terminal"}},
              openapi_extra={"requestBody": {"content": {
        "application/json": {"schema": CancelRequest.model_json_schema()},
    }}})
    async def cancel_run(run_id: str, request: Request):
        identity = await identity_for(request)
        body = await _body(request, limits.request_timeout_seconds, optional=True)
        try:
            CancelRequest.model_validate_json(body or b"{}")
        except ValidationError:
            raise HTTPException(422, "invalid_request") from None
        store = app.state.conversations

        def owns_thread(thread_id: str) -> bool:
            return identity.allows(thread_id) or (store is not None and store.find(identity, thread_id) is not None)

        state = registry().request_cancel(run_id, identity, authorize=owns_thread)
        return JSONResponse({"run_id": run_id, "scope": "run", "state": state},
                            status_code=202 if state == "cancel_requested" else 200,
                            headers={"Cache-Control": "no-store"})

    return app


def local_request(request: Request) -> bool:
    if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
        return False
    if request.url.hostname not in {"127.0.0.1", "localhost", "::1"}:
        return False
    origin = request.headers.get("origin")
    if origin:
        try:
            parsed = urlsplit(origin)
        except ValueError:
            return False
        return (parsed.scheme, parsed.netloc) == (request.url.scheme, request.url.netloc)
    return True


def create_demo_app(*, retrieval: RetrievalIndex | None = None) -> FastAPI:
    """명시적으로 선택한 loopback 합성 데모. 실제 사용자 인증이 아니다."""
    async def local_identity(request: Request) -> AuthContext | None:
        if not local_request(request):
            return None
        return AuthContext("synthetic-user", frozenset({"synthetic-thread"}))

    return create_app(authenticate=local_identity, retrieval=retrieval)
