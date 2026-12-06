"""The observer accepts body fragmentation without hiding malformed or delayed frames."""
import asyncio

import pytest
from pydantic import ValidationError

from aims_agent.models import Event
from http_helpers import Exchange, assert_sequence


def event(seq, kind, payload):
    return Event(run_id="test-run", seq=seq, type=kind,
                 timestamp="2026-10-15T00:00:00Z", payload=payload)


async def start_response(exchange):
    await exchange.send({"type": "http.response.start", "status": 200, "headers": [
        (b"content-type", b"text/event-stream"), (b"x-aims-run-id", b"test-run"),
    ]})


@pytest.mark.parametrize("chunking", ["per-frame", "coalesced", "bytewise"])
def test_complete_frames_are_visible_before_response_end_for_any_chunking(chunking):
    # A small stream sample; runner state transitions are tested in test_agent.py.
    expected = [event(1, "run.started", {}), event(2, "answer.delta", {
        "answer_id": "answer", "bundle_id": "bundle", "generation": "generation",
        "part_index": 0, "text": "합성 발췌",
    }), event(3, "run.cancelled", {})]
    frames = [e.to_sse().encode("utf-8") for e in expected]
    wire = b"".join(frames)
    ends = [sum(map(len, frames[:i + 1])) for i in range(len(frames))]
    chunks = frames if chunking == "per-frame" else (
        [wire] if chunking == "coalesced" else [wire[i:i + 1] for i in range(len(wire))]
    )

    async def scenario():
        exchange = Exchange(None)
        await start_response(exchange)
        delivered = 0
        for chunk in chunks:
            await exchange.send({"type": "http.response.body", "body": chunk, "more_body": True})
            delivered += len(chunk)
            assert exchange.events == expected[:sum(end <= delivered for end in ends)]
        # These events must already be readable while the response is still open.
        assert [await exchange.next_event() for _ in expected] == expected
        await exchange.send({"type": "http.response.body", "body": b"", "more_body": False})
        assert exchange.body == wire
        assert exchange.events == expected
        assert_sequence(exchange)

    asyncio.run(scenario())


@pytest.mark.parametrize("fault,error", [
    ("id", AssertionError), ("type", AssertionError),
    ("json", ValidationError), ("unfinished", AssertionError),
])
def test_malformed_or_unfinished_frames_still_fail(fault, error):
    wire = event(1, "run.started", {}).to_sse().encode()
    if fault == "id":
        wire = wire.replace(b"id: 1\n", b"id: 2\n", 1)
    elif fault == "type":
        wire = wire.replace(b"event: run.started\n", b"event: run.cancelled\n", 1)
    elif fault == "json":
        wire = b"id: 1\nevent: run.started\ndata: {\n\n"
    else:
        wire = wire[:-1]

    async def scenario():
        exchange = Exchange(None)
        await start_response(exchange)
        with pytest.raises(error):
            await exchange.send({"type": "http.response.body", "body": wire, "more_body": True})
            await exchange.send({"type": "http.response.body", "body": b"", "more_body": False})
        assert exchange.events == []

    asyncio.run(scenario())
