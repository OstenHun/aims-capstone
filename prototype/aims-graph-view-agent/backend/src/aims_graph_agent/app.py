"""FastAPI application factory and HTTP endpoints."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import os
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse, StreamingResponse

from .graph_catalog import DEFAULT_GRAPH_CATALOG, GraphCatalog
from .llm import AimsLiteLLMPlanner, planner_from_environment
from .planner import Planner
from .registry import RunRegistry
from .schemas import CancelResponse, HealthResponse, RunRequest
from .streaming import stream_run
from .dataset_loader import DatasetUnavailable, resolve_excerpt, snapshot


def create_app(
    *,
    catalog: GraphCatalog | None = None,
    planner: Planner | None = None,
    registry: RunRegistry | None = None,
    run_id_factory: Callable[[], UUID] | None = None,
    local_data_enabled: bool | None = None,
) -> FastAPI:
    selected_planner = planner if planner is not None else planner_from_environment()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            # Injected planners are owned by their caller. Close only the client
            # constructed from this application's environment configuration.
            if planner is None and isinstance(selected_planner, AimsLiteLLMPlanner):
                await selected_planner.aclose()

    app = FastAPI(
        title="AIMS Graph View Agent PoC",
        version="0.1.0",
        description="Command-first graph control followed by answer streaming.",
        lifespan=lifespan,
    )
    app.state.graph_catalog = catalog or DEFAULT_GRAPH_CATALOG
    app.state.planner = selected_planner
    app.state.run_registry = registry or RunRegistry()
    app.state.run_id_factory = run_id_factory or uuid4
    app.state.local_data_explicit = local_data_enabled is not None
    app.state.local_data_enabled = local_data_enabled if local_data_enabled is not None else os.getenv("AIMS_LOCAL_DATASETS") == "1"

    def require_local(request: Request) -> None:
        host = request.client.host if request.client else ""
        test_client = app.state.local_data_explicit and host == "testclient"
        origin = request.headers.get("origin")
        origin_host = urlparse(origin).hostname if origin else None
        origin_ok = origin is None or origin_host in {"127.0.0.1", "::1", "localhost"}
        requested_host = request.url.hostname
        host_ok = requested_host in {"127.0.0.1", "::1", "localhost"} or (test_client and requested_host == "testserver")
        if not app.state.local_data_enabled or not origin_ok or not host_ok or (host not in {"127.0.0.1", "::1", "localhost"} and not test_client):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "local_dataset_unavailable"}, headers={"Cache-Control": "no-store"})

    @app.get("/v1/local/datasets/{dataset_id}/snapshot")
    async def local_snapshot(request: Request, dataset_id: str, generation: str, mode: str = "synthetic") -> JSONResponse:
        require_local(request)
        if mode not in {"synthetic", "real"}:
            raise HTTPException(status_code=400, detail={"code": "invalid_dataset_mode"}, headers={"Cache-Control": "no-store"})
        try:
            return JSONResponse(snapshot(mode=mode, dataset_id=dataset_id, generation=generation), headers={"Cache-Control": "no-store"})  # type: ignore[arg-type]
        except DatasetUnavailable as exc:
            raise HTTPException(status_code=404, detail={"code": str(exc)}, headers={"Cache-Control": "no-store"}) from exc

    @app.get("/v1/local/datasets/{dataset_id}/sources/{source_id}/excerpts/{excerpt_id}")
    async def local_excerpt(request: Request, dataset_id: str, source_id: str, excerpt_id: str, generation: str, version: str, dataset_sha256: str, mode: str = "synthetic", policy: str = "ams-visible") -> JSONResponse:
        require_local(request)
        if mode not in {"synthetic", "real"}:
            raise HTTPException(status_code=400, detail={"code": "invalid_dataset_mode"}, headers={"Cache-Control": "no-store"})
        try:
            return JSONResponse(resolve_excerpt(mode=mode, dataset_id=dataset_id, generation=generation, source_id=source_id, excerpt_id=excerpt_id, version=version, dataset_sha256=dataset_sha256, policy=policy), headers={"Cache-Control": "no-store"})  # type: ignore[arg-type]
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail={"code": "source_unavailable"}, headers={"Cache-Control": "no-store"}) from exc
        except DatasetUnavailable as exc:
            raise HTTPException(status_code=404, detail={"code": str(exc)}, headers={"Cache-Control": "no-store"}) from exc

    @app.get("/healthz", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse()

    @app.post(
        "/v1/agent/runs",
        responses={
            200: {
                "description": "A validated command-first SSE event stream.",
                "content": {"text/event-stream": {}},
            }
        },
    )
    async def start_run(run_request: RunRequest) -> StreamingResponse:
        run_id = app.state.run_id_factory()
        run_key = str(run_id)
        if not app.state.run_registry.register(run_key):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "run_id_collision"},
            )

        body = stream_run(
            request=run_request,
            run_id=run_id,
            registry=app.state.run_registry,
            catalog=app.state.graph_catalog,
            planner=app.state.planner,
        )
        return StreamingResponse(
            body,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
                "X-AIMS-Run-ID": run_key,
            },
        )

    @app.post(
        "/v1/agent/runs/{run_id}/cancel",
        response_model=CancelResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    async def cancel_run(run_id: UUID) -> CancelResponse:
        if not app.state.run_registry.request_cancel(str(run_id)):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "run_not_active"},
            )
        return CancelResponse(run_id=run_id)

    return app


app = create_app()
