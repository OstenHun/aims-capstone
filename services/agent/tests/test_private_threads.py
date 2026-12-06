"""Real SQLite and the ASGI entry points for the local draft workspace."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from secrets import token_hex

import httpx2
import pytest

from aims_agent.app import create_demo_app
from aims_agent.private_threads import ThreadError, ThreadStore, empty_view
from aims_agent.thread_http import install_private_threads


def test_revisions_survive_restart_and_isolate_owners(tmp_path):
    path = tmp_path / "threads.db"
    store = ThreadStore(path)
    first = store.create("one", "첫 질문")
    second = store.create("one", "별도 초안")
    assert store.page("two", "active", 20, None)["items"] == []
    page = store.page("one", "active", 1, None)
    assert page["items"][0]["thread_id"] == second["thread_id"]
    assert store.page("one", "active", 1, page["next_cursor"])["items"][0]["thread_id"] == first["thread_id"]
    with pytest.raises(ThreadError, match="cursor_expired"):
        store.page("one", "archived", 1, page["next_cursor"])
    first_id = first["thread_id"]
    with pytest.raises(ThreadError, match="resource_unavailable"):
        store.snapshot("two", first_id)

    def save(value):
        try:
            return store.save("one", first_id, f'"{first["view_revision"]}"', value)["view_revision"]
        except ThreadError as exc:
            return exc.status

    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes = list(workers.map(save, ["첫 번째 창", "두 번째 창"]))
    assert outcomes.count(412) == 1
    with pytest.raises(ThreadError, match="cursor_expired"):
        store.page("one", "active", 1, page["next_cursor"])
    reopened = ThreadStore(path)
    saved = reopened.snapshot("one", first_id)
    assert saved["view_state"]["draft"] in {"첫 번째 창", "두 번째 창"}
    assert reopened.snapshot("one", second["thread_id"])["view_state"]["draft"] == ""
    archived = reopened.edit("one", first_id, f'"{first["metadata_revision"]}"', {"status": "archived"})
    with pytest.raises(ThreadError, match="conversation_archived"):
        reopened.save("one", first_id, f'"{saved["view_revision"]}"', "보관 후 늦은 저장")
    assert archived["view_revision"] == saved["view_revision"]
    assert [row["thread_id"] for row in reopened.page("one", "archived", 20, None)["items"]] == [first_id]
    active = reopened.edit("one", first_id, f'"{archived["metadata_revision"]}"', {"status": "active"})
    reopened.edit("one", first_id, f'"{active["metadata_revision"]}"', None)
    with pytest.raises(ThreadError, match="resource_unavailable"):
        reopened.save("one", first_id, f'"{saved["view_revision"]}"', "늦은 저장")


def test_private_http_contract_and_local_credential(tmp_path):
    async def scenario():
        app = create_demo_app()
        key = token_hex(32)
        install_private_threads(app, tmp_path / "threads.db", key)
        base = "/api/v1/conversations"
        transport = httpx2.ASGITransport(app=app, client=("127.0.0.1", 5000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            denied = await client.get(base)
            assert denied.status_code == 401
            assert set(denied.json()) == {"message", "code", "correlation_id"}
            client.auth = ("aims", key)
            assert (await client.get(base, headers={"origin": "http://example.invalid"})).status_code == 404
            assert (await client.post(base, json={"owner_id": "other"})).status_code == 422
            assert (await client.post(base, content=br'{"title":"\ud800"}',
                                      headers={"content-type": "application/json"})).status_code == 422
            created = await client.post(base, json={"title": "  복원  "})
            assert created.status_code == 201
            row = created.json()
            assert row["title"] == "복원" and created.headers["etag"] == f'"{row["metadata_revision"]}"'
            path = base + "/" + row["thread_id"]
            snap = (await client.get(path)).json()
            assert snap["view_state"] == empty_view() and snap["messages"] == []
            assert (await client.get(base + "?status=invalid")).status_code == 422
            assert (await client.put(path + "/view-state", json=empty_view("질문"))).status_code == 428
            headers = {"if-match": f'"{row["view_revision"]}"'}
            unsupported = {**empty_view(), "selected_evidence": {"evidence_id": "unverified"}}
            assert (await client.put(path + "/view-state", headers=headers, json=unsupported)).status_code == 422
            typed_view = empty_view("질문")
            typed_view["graph"]["viewport"]["zoom"] = True
            assert (await client.put(path + "/view-state", headers=headers, json=typed_view)).status_code == 422
            typed_view["graph"]["viewport"]["zoom"] = 1.0
            saved = await client.put(path + "/view-state", headers=headers, json=typed_view)
            assert saved.status_code == 200 and saved.headers["cache-control"] == "no-store"
            assert (await client.put(path + "/view-state", headers=headers, json=empty_view("다른 창"))).status_code == 412
            assert (await client.get(path)).json()["view_state"]["draft"] == "질문"
            assert (await client.delete(path, headers={"if-match": created.headers["etag"]})).status_code == 204
            assert (await client.get(path)).status_code == 404
        default = create_demo_app()
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=default), base_url="http://127.0.0.1") as client:
            assert (await client.get(base)).status_code == 404
    asyncio.run(scenario())
