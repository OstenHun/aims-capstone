"""Server-owned execution. HTTP clients may detach without cancelling these tasks."""
import asyncio
from dataclasses import dataclass
import logging
import sqlite3

from anyio import CancelScope
from starlette.concurrency import run_in_threadpool

from .knowledge import AuthContext
from .models import RunRequest
from .private_threads import ThreadError
from .runner import run_agent

logger = logging.getLogger(__name__)


async def validated_result(events):
    answer = None
    complete = False
    async for event in events:
        payload = event.payload
        if event.type == "answer.started":
            citations = [{**item, "verification": "verified", "citation_precision": "block_range"}
                         for item in payload["citations"]]
            answer = {**payload, "citations": citations, "parts": []}
        elif event.type == "answer.delta" and answer is not None:
            answer["parts"].append(payload["text"])
        elif event.type == "answer.completed" and answer is not None:
            complete = len(answer["parts"]) == len(answer["claims"]) == payload["part_count"]
        elif event.type == "result.invalidated":
            answer = None
            complete = False
        elif event.type == "run.completed":
            if payload["outcome"] == "abstained":
                return {"state": "abstained", "reason": payload["reason_code"]}
            if complete and answer:
                return {"state": "completed", "answer": answer}
        elif event.type == "run.cancelled":
            return {"state": "cancelled"}
    return {"state": "error", "error": "generation_failed"}


@dataclass
class Job:
    thread_id: str
    cancel: asyncio.Event
    task: asyncio.Task


class PrivateRunWorker:
    answer_mode = "example_citations"

    def __init__(self, store, knowledge, *, generator=None, budget=None):
        self.store = store
        self.knowledge = knowledge
        self.generator = generator
        self.budget = budget
        self.jobs: dict[str, Job] = {}
        self.unrecorded: dict[str, str] = {}
        self.admission = asyncio.Lock()
        self.stopping = True
        self.lease = None

    async def start(self, providers):
        # A second process using the same DB must not mark the first process's live jobs interrupted.
        self.lease = sqlite3.connect(str(self.store.path) + ".worker", timeout=0)
        try:
            self.lease.execute("BEGIN EXCLUSIVE")
            await run_in_threadpool(self.store.recover)
        except BaseException:
            self.lease.close()
            self.lease = None
            raise
        self.providers = providers
        self.stopping = False

    async def submit(self, owner, request_id, request: RunRequest, draft_match=None):
        # Keep the committed admission and task registration together, even across client cancellation.
        with CancelScope(shield=True):
            async with self.admission:
                if self.stopping:
                    raise ThreadError(503, "dependency_unavailable")
                await self.reconcile(owner)
                handle, created = await run_in_threadpool(self.store.accept, owner, request.thread_id,
                                                         request_id, request.question, draft_match)
                if created:
                    run_id = handle["run_id"]
                    cancel = asyncio.Event()
                    task = asyncio.create_task(self.execute(owner, request, run_id, cancel))
                    self.jobs[run_id] = Job(request.thread_id, cancel, task)
                return handle

    async def generate_result(self, owner, request, run_id, cancel):
        identity = AuthContext(owner, frozenset({request.thread_id}))
        events = run_agent(request, identity, self.knowledge, provider_tasks=self.providers, run_id=run_id, cancel=cancel)
        try:
            return await validated_result(events)
        finally:
            await events.aclose()

    async def execute(self, owner, request, run_id, cancel):
        try:
            try:
                result = await self.generate_result(owner, request, run_id, cancel)
            except Exception:
                result = {"state": "error", "error": "generation_failed"}
            if self.stopping and result["state"] == "cancelled":
                result = {"state": "interrupted", "error": "interrupted"}
            await self.persist(owner, run_id, result)
        finally:
            self.jobs.pop(run_id, None)

    async def persist(self, owner, run_id, result):
        # A transient busy writer can clear. Retry the original result before discarding it.
        for delay in (0, 0.15, 0.4):
            if delay:
                await asyncio.sleep(delay)
            try:
                await run_in_threadpool(self.store.finish, owner, run_id, **result)
                return
            except ThreadError as exc:
                if exc.status == 404:
                    return
            except Exception:
                break
        logger.warning("Could not persist local run %s", run_id)
        self.unrecorded[run_id] = owner
        try:
            await self.reconcile(owner)
        except ThreadError:
            # Subsequent reads retry only the failure marker. They return 503 while storage is unavailable.
            pass

    async def reconcile(self, owner):
        for run_id, principal in tuple(self.unrecorded.items()):
            if principal != owner:
                continue
            try:
                await run_in_threadpool(self.store.finish, owner, run_id, "error",
                                        save_state="failed", error="persistence_unavailable")
            except ThreadError as exc:
                if exc.status != 404:
                    raise
            except Exception:
                raise ThreadError(503, "persistence_unavailable") from None
            self.unrecorded.pop(run_id, None)

    async def cancel(self, owner, run_id):
        async with self.admission:
            state = await run_in_threadpool(self.store.cancel, owner, run_id)
            job = self.jobs.get(run_id)
            if state == "cancel_requested" and job:
                job.cancel.set()
            return state

    async def delete(self, owner, thread_id, match):
        async with self.admission:
            await run_in_threadpool(self.store.edit, owner, thread_id, match, None)
            for job in self.jobs.values():
                if job.thread_id == thread_id:
                    job.cancel.set()

    async def stop(self):
        async with self.admission:
            self.stopping = True
            jobs = list(self.jobs.values())
            for job in jobs:
                job.cancel.set()
        try:
            await asyncio.gather(*(job.task for job in jobs), return_exceptions=True)
        finally:
            if self.lease is not None:
                self.lease.close()
                self.lease = None
