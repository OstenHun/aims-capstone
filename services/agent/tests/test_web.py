"""Static web and Agent share an origin without weakening the demo boundary."""
import asyncio
import json

import httpx2
import pytest

from aims_agent.app import create_app, create_demo_app
from aims_agent.server import mount_web
from http_helpers import PAYLOAD, RUN_PATH


def test_web_requires_an_explicit_built_directory(tmp_path):
    with pytest.raises(ValueError, match="index.html"):
        mount_web(create_demo_app(), tmp_path)
    with pytest.raises(FileNotFoundError):
        mount_web(create_demo_app(), tmp_path / "missing")


@pytest.mark.parametrize("origin,host,status", [
    ("http://127.0.0.1:8001", "127.0.0.1:8001", 200),
    ("http://localhost:8001", "localhost:8001", 200),
    ("http://127.0.0.1:3000", "127.0.0.1:8001", 401),
    ("https://outside.invalid", "127.0.0.1:8001", 401),
    ("null", "127.0.0.1:8001", 401),
    ("http://outside.invalid", "outside.invalid", 401),
])
def test_mounted_web_preserves_api_host_origin_headers_and_cancel(tmp_path, origin, host, status):
    (tmp_path / "index.html").write_text("<h1>AIMS</h1>", encoding="utf-8")
    (tmp_path / "asset.js").write_text("console.log('local')", encoding="utf-8")
    (tmp_path.parent / "private-web-test.txt").write_text("outside export", encoding="utf-8")

    async def scenario():
        app = create_demo_app()
        mount_web(app, tmp_path)
        async with app.router.lifespan_context(app), httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app, client=("127.0.0.1", 12345)), base_url="http://127.0.0.1:8001",
        ) as client:
            assert (await client.get("/")).text == "<h1>AIMS</h1>"
            assert (await client.get("/asset.js")).status_code == 200
            assert (await client.get("/missing")).status_code == 404
            assert (await client.get("/%2e%2e/private-web-test.txt")).status_code == 404
            assert (await client.get("/healthz")).json()["status"] == "ok"
            headers = {"origin": origin, "host": host}
            response = await client.post(RUN_PATH, json=PAYLOAD, headers=headers)
            assert response.status_code == status
            run_id = response.headers.get("x-aims-run-id", "unknown")
            cancel = await client.post(f"{RUN_PATH}/{run_id}/cancel", json={"scope": "run"}, headers=headers)
            if status == 200:
                events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
                assert {e["run_id"] for e in events} == {run_id}
                assert events[-1]["type"] == "run.completed"
                assert response.headers["cache-control"] == "no-store, no-transform"
                assert cancel.status_code == 200
                assert cancel.json()["state"] == "already_terminal"
            else:
                assert cancel.status_code == 401
            assert app.state.runs.active_count == 0
    asyncio.run(scenario())


def test_web_mount_does_not_supply_identity_to_default_app(tmp_path):
    (tmp_path / "index.html").write_text("AIMS", encoding="utf-8")

    async def scenario():
        app = create_app()
        mount_web(app, tmp_path)
        async with app.router.lifespan_context(app), httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://localhost",
        ) as client:
            assert (await client.post(RUN_PATH, json=PAYLOAD)).status_code == 401
    asyncio.run(scenario())
