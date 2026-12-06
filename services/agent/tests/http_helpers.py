"""실제 ASGI send/receive를 제어한다. 응답 전체를 모으기 전에 헤더·프레임을 읽는다."""
import asyncio
import json

from aims_agent.knowledge import AuthContext, FakeKnowledge
from aims_agent.models import Event

QUESTION = "합성 테스트 프로젝트는 무엇을 검증하나요?"
RUN_PATH = "/experimental/agent/runs"
PAYLOAD = {"thread_id": "synthetic-thread", "question": QUESTION}


async def authenticate(request):
    # 이 헤더 기반 신원은 테스트에 주입한 함수에만 존재한다.
    principal = request.headers.get("x-test-user", "owner")
    if principal == "anonymous":
        return None
    return AuthContext(principal, frozenset({"synthetic-thread"}))


class Exchange:
    def __init__(self, app, *, path=RUN_PATH, payload=PAYLOAD, raw=None, headers=(),
                 method="POST", spec="2.4", before_send=None, body_complete=True):
        self.app = app
        self.before_send = before_send
        self.messages = []
        self.events = []
        self._pending_frame = b""
        self.headers_ready = asyncio.Event()
        self.frames = asyncio.Queue()
        self.incoming = asyncio.Queue()
        self.scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": spec},
            "http_version": "1.1", "method": method, "scheme": "http", "path": path,
            "raw_path": path.encode(), "root_path": "", "query_string": b"",
            "headers": [(b"host", b"localhost"), (b"content-type", b"application/json"), *headers],
            "server": ("localhost", 8001), "client": ("127.0.0.1", 40000),
        }
        body = json.dumps(payload, ensure_ascii=False).encode() if raw is None else raw
        self.incoming.put_nowait({"type": "http.request", "body": body, "more_body": not body_complete})
        self.task = None

    @property
    def status(self):
        return next(m["status"] for m in self.messages if m["type"] == "http.response.start")

    @property
    def headers(self):
        return dict(next(m["headers"] for m in self.messages if m["type"] == "http.response.start"))

    @property
    def body(self):
        return b"".join(m.get("body", b"") for m in self.messages)

    async def receive(self):
        return await self.incoming.get()

    async def send(self, message):
        if self.before_send is not None:
            await self.before_send(message)
        self.messages.append(message.copy())
        if message["type"] == "http.response.start":
            self.headers_ready.set()
        elif message["type"] == "http.response.body" and b"text/event-stream" in self.headers.get(b"content-type", b""):
            self._pending_frame += message.get("body", b"")
            while b"\n\n" in self._pending_frame:
                raw_frame, _, self._pending_frame = self._pending_frame.partition(b"\n\n")
                # Decode only complete frames: even a UTF-8 character may cross body boundaries.
                frame = raw_frame.decode()
                event = Event.model_validate_json(frame.split("data: ", 1)[1].strip())
                assert frame.startswith(f"id: {event.seq}\nevent: {event.type}\ndata: ")
                self.events.append(event)
                self.frames.put_nowait(event)
            if not message.get("more_body", False):
                assert not self._pending_frame, "SSE response ended with an incomplete frame"

    def start(self):
        self.task = asyncio.create_task(self.app(self.scope, self.receive, self.send))
        return self

    async def wait(self):
        await asyncio.wait_for(self.task, 2)
        return self

    async def next_event(self):
        return await asyncio.wait_for(self.frames.get(), 1)

    def disconnect(self):
        self.incoming.put_nowait({"type": "http.disconnect"})


class WaitingKnowledge(FakeKnowledge):
    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cleaned = asyncio.Event()

    async def retrieve(self, *args):
        self.started.set()
        try:
            await self.release.wait()
            return await super().retrieve(*args)
        finally:
            self.cleaned.set()


def assert_sequence(exchange):
    events = exchange.events
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert {e.run_id for e in events} == {exchange.headers[b"x-aims-run-id"].decode()}
    assert [e for e in events if e.type in {"run.completed", "run.error", "run.cancelled"}] == [events[-1]]
