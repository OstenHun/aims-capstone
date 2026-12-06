"""Local credential boundary for private conversations and server-owned fixture runs."""
import base64
import binascii
from hashlib import sha256
import hmac
import json
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from .app import _body, local_request
from .models import RunRequest
from .knowledge import FakeKnowledge
from .private_run_store import PRODUCT_PROTOCOL, RunStore, normalize_question
from .private_run_worker import PrivateRunWorker
from .private_threads import ThreadError, empty_view


def invalid():
    return ThreadError(422, "invalid_request")


def _title(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 200:
        raise invalid()
    return value.strip()


def _query(request, allowed):
    params = request.query_params
    if any(key not in allowed or len(params.getlist(key)) != 1 for key in params):
        raise invalid()
    value = params.get("limit", "20")
    if not value.isascii() or not value.isdecimal() or len(value) > 3 or not 1 <= int(value) <= 100:
        raise invalid()
    return int(value)


async def _object(request):
    try:
        body = await _body(request, 5)
        value = json.loads(body)
        # Escaped lone surrogates are JSON-decodable but cannot be stored as SQLite UTF-8.
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if not isinstance(value, dict):
            raise invalid()
        return value
    except HTTPException as exc:
        raise ThreadError(exc.status_code, "invalid_request") from None
    except (ValueError, RecursionError):
        raise invalid() from None


def _response(data, revision=None, status=200):
    headers = {"Cache-Control": "no-store"}
    if revision:
        headers["ETag"] = f'"{data[revision]}"'
    return JSONResponse(data, status_code=status, headers=headers)


def _matches_view(value, expected):
    if isinstance(expected, dict):
        return (isinstance(value, dict) and value.keys() == expected.keys()
                and all(_matches_view(value[k], item) for k, item in expected.items()))
    # All lists in this draft-only profile are empty. JSON has a single numeric type.
    if type(expected) in (int, float):
        return type(value) in (int, float) and value == expected
    return type(value) is type(expected) and value == expected


def install_private_threads(app: FastAPI, path: Path, key: str, *, knowledge: FakeKnowledge | None = None,
                            generator=None, budget=None):
    """A local key proves possession. It grants no team identity or source access."""
    if len(key) < 32 or len(key) > 256 or not key.isascii() or not key.isalnum():
        raise ValueError("Use a generated local conversation key with 32–256 ASCII letters or digits.")
    expected = sha256(("aims:" + key).encode()).digest()
    owner = expected.hex()
    fixture = knowledge if knowledge is not None else FakeKnowledge()
    store = RunStore(path, source_revision=fixture.source_revision())
    if generator is None:
        worker = PrivateRunWorker(store, fixture)
    else:
        from .chat import ChatWorker
        worker = ChatWorker(store, fixture, generator=generator, budget=budget)
    app.state.private_worker = worker
    app.state.private_generator = generator
    runs = APIRouter(prefix="/api/v1/agent/runs")
    router = APIRouter(prefix="/api/v1/conversations")

    def authorize(request):
        if not local_request(request) or request.headers.get("sec-fetch-site") == "cross-site":
            raise ThreadError(404, "resource_unavailable")
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        try:
            credential = base64.b64decode(token, validate=True) if scheme.lower() == "basic" else b""
        except (ValueError, binascii.Error):
            credential = b""
        if not hmac.compare_digest(sha256(credential).digest(), expected):
            raise ThreadError(401, "authentication_required")
        return owner

    @app.exception_handler(ThreadError)
    async def thread_error(request, exc):
        headers = {"Cache-Control": "no-store"}
        if exc.status == 401:
            headers["WWW-Authenticate"] = 'Basic realm="AIMS local conversations"'
        return JSONResponse({"code": exc.code, "message": exc.code, "correlation_id": uuid4().hex},
                            status_code=exc.status, headers=headers)

    @router.post("")
    async def create(request: Request):
        principal = authorize(request)
        _query(request, set())
        data = await _object(request)
        if data.keys() - {"title"}:
            raise invalid()
        result = await run_in_threadpool(store.create, principal, _title(data.get("title", "새 대화")))
        return _response(result, "metadata_revision", 201)

    @router.get("")
    async def conversations(request: Request):
        principal = authorize(request)
        await worker.reconcile(principal)
        limit = _query(request, {"limit", "status", "cursor"})
        status = request.query_params.get("status", "active")
        if status not in {"active", "archived"}:
            raise invalid()
        return _response(await run_in_threadpool(store.page, principal, status, limit, request.query_params.get("cursor")))

    @router.get("/{thread_id}")
    async def snapshot(request: Request, thread_id: str):
        principal = authorize(request)
        await worker.reconcile(principal)
        limit = _query(request, {"limit", "message_cursor"})
        data = await run_in_threadpool(store.snapshot, principal, thread_id, limit, request.query_params.get("message_cursor"))
        return _response(data, "metadata_revision")

    @router.api_route("/{thread_id}", methods=["PATCH", "DELETE"])
    async def edit(request: Request, thread_id: str):
        principal = authorize(request)
        _query(request, set())
        changes = None
        if request.method == "PATCH":
            changes = await _object(request)
            if not changes or changes.keys() - {"title", "status"}:
                raise invalid()
            if "title" in changes:
                changes["title"] = _title(changes["title"])
            if "status" in changes and changes["status"] not in ("active", "archived"):
                raise invalid()
        match = request.headers.get("if-match")
        if changes is None:
            await worker.delete(principal, thread_id, match)
            return Response(status_code=204, headers={"Cache-Control": "no-store"})
        result = await run_in_threadpool(store.edit, principal, thread_id, match, changes)
        return _response(result, "metadata_revision")

    @router.put("/{thread_id}/view-state")
    async def save(request: Request, thread_id: str):
        principal = authorize(request)
        _query(request, set())
        data = await _object(request)
        draft = data.get("draft")
        if not isinstance(draft, str) or len(draft) > 1000:
            raise invalid()
        if not _matches_view(data, empty_view(draft)):
            raise invalid()
        result = await run_in_threadpool(store.save, principal, thread_id, request.headers.get("if-match"), draft)
        return _response(result, "view_revision")

    @runs.post("")
    async def submit(request: Request):
        principal = authorize(request)
        _query(request, set())
        data = await _object(request)
        required = {"protocol_version", "thread_id", "client_request_id", "question", "scope"}
        if (not required <= data.keys() or data.keys() - required - {"expected_answer_mode"}
                or data["protocol_version"] != PRODUCT_PROTOCOL or data["scope"] != {"mode": "all_authorized"}):
            raise invalid()
        expected_mode = data.get("expected_answer_mode", "example_citations")
        if expected_mode not in ("example_citations", "general_chat"):
            raise invalid()
        if expected_mode != worker.answer_mode:
            raise ThreadError(409, "conversation_mode_changed")
        if not isinstance(data["client_request_id"], str) or not isinstance(data["question"], str):
            raise invalid()
        try:
            request_id = str(UUID(data["client_request_id"]))
            question = RunRequest(thread_id=data["thread_id"], question=normalize_question(data["question"]))
        except ValueError:
            raise invalid() from None
        return _response(await worker.submit(principal, request_id, question, request.headers.get("if-match")), status=202)

    @runs.get("/{run_id}")
    async def run_status(request: Request, run_id: str):
        principal = authorize(request)
        await worker.reconcile(principal)
        _query(request, set())
        return _response(await run_in_threadpool(store.status, principal, run_id))

    @runs.post("/{run_id}/cancel")
    async def cancel(request: Request, run_id: str):
        principal = authorize(request)
        _query(request, set())
        if await _object(request) != {"scope": "run"}:
            raise invalid()
        state = await worker.cancel(principal, run_id)
        return _response({"run_id": run_id, "scope": "run", "state": state},
                         status=202 if state == "cancel_requested" else 200)

    app.include_router(runs)
    app.include_router(router)
    app.state.private_threads_enabled = True
