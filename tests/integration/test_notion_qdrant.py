"""Opt-in lifecycle check against a disposable collection on a loopback Qdrant."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from threading import Thread
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest


def request(method, url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    with urlopen(Request(url, data=data, method=method, headers={"Content-Type": "application/json"}),
                 timeout=5) as response:
        return json.load(response)


@contextmanager
def embeddings():
    # A fixed vector makes the data-lifecycle assertions independent of model quality.
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            result = {"model": body["model"], "data": [
                {"index": i, "embedding": [1., 0., 0.]}
                for i in range(len(body["input"]))
            ]}
            data = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1/embeddings"
        finally:
            server.shutdown()
            thread.join()


def test_published_notion_document_lifecycle(monkeypatch, tmp_path):
    base = os.getenv("AIMS_TEST_QDRANT")
    if not base:
        pytest.skip("Set AIMS_TEST_QDRANT to an isolated loopback Qdrant")
    assert urlsplit(base).hostname in ("localhost", "127.0.0.1", "::1")
    from aims_agent.qdrant_store import Chunk, QdrantStore
    from aims_agent.member_graph import MemberGraph, project_key
    from aims_ingestion.notion import Notion
    from aims_ingestion.sync import synchronize
    from aims_agent.app import create_app
    from aims_agent.member_retrieval import member_authenticator
    from aims_agent.models import RETRIEVAL_PROTOCOL
    from fastapi.testclient import TestClient

    collection = "aims_test_" + uuid4().hex
    source, page, block = (uuid4() for _ in range(3))
    status = "In progress"
    text = "시험 원문입니다."
    title = "시험용 문서"
    project = "AIMS(Aolda Intelligence Management System)"
    notion = Notion("test", str(source), project, Chunk)

    def notion_request(method, path, body=None):
        record = {"id": str(page), "last_edited_time": "2026-10-21T01:00:00.000Z",
                  "parent": {"data_source_id": str(source)}, "properties": {
                      "문서명": {"type": "title", "title": [{"plain_text": title}]},
                      "프로젝트명": {"select": {"name": project}}, "Status": {"status": {"name": status}}}}
        if path == f"data_sources/{source}":
            return {"properties": {prop: {"type": kind, kind: {"options": [{"name": val}]}}
                    for prop, kind, val in [("Status", "status", "Done"), ("프로젝트명", "select", project)]}}
        if path == f"data_sources/{source}/query":
            rows = [] if "and" in body["filter"] and status != "Done" else [record]
            return {"results": rows, "has_more": False}
        if path == f"pages/{page}":
            return record
        assert path.startswith(f"blocks/{page}/children?") and method == "GET"
        return {"results": [{"type": "paragraph", "id": str(block), "has_children": False,
                "paragraph": {"rich_text": [{"plain_text": text}]}}], "has_more": False}

    monkeypatch.setattr(notion, "request", notion_request)
    endpoint = f"{base}/collections/{collection}"
    request("PUT", endpoint, {"vectors": {"size": 3, "distance": "Cosine"}})
    try:
        with embeddings() as encoder:
            store = QdrantStore(endpoint, "", encoder, "test-model", 3, "", "", None)
            app = create_app(member_store=store, graph=MemberGraph(store, catalog_seconds=0), authenticate=member_authenticator("x"*32, "https://test.invalid"))
            state = tmp_path / "sync.sqlite"
            with TestClient(app, headers={"X-Aims-Member-Id": "member", "X-Aims-Gateway-Key": "x"*32}) as client:
                assert client.get("/healthz").json()["retrieval_backend"] == "qdrant"
                thread = client.post("/experimental/agent/conversations").json()["thread_id"]

                def member_map():
                    # The document's project, opened under the board that takes sources without a workspace;
                    # a development project opens on its facets, so read its unfolded document list.
                    response = client.get("/experimental/graph", params={
                        "thread_id": "aims-member-map", "expand": "docs:" + project_key("projects", project)})
                    assert response.status_code == 200
                    return response.json()

                document_id = "notion:" + str(page)

                def ask(question):
                    response = client.post("/experimental/agent/runs", json={
                        "protocol_version": RETRIEVAL_PROTOCOL, "thread_id": thread, "question": question})
                    assert response.status_code == 200
                    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]

                def run_sync():
                    return synchronize("incremental", state, notion, store)

                assert run_sync()["published"] == 0
                assert any(e["payload"].get("status") == "no_results" for e in ask("시험 문서"))
                assert document_id not in {node["id"] for node in member_map()["nodes"]}
                status = "Done"
                assert run_sync()["published"] == 1
                graph = member_map()
                assert graph["dataset_id"] == "aims-notion"
                assert {node["id"]: node["label"] for node in graph["nodes"]}[document_id] == "시험용 문서"
                binding, = graph["bindings"]
                assert {"kind": "node", "id": document_id} in binding["targets"]
                assert binding["citation"]["locator"]["block_id"] == str(block)
                first = ask("시험 문서")
                assert any(e["payload"].get("generation") == graph["generation"] for e in first)
                assert binding["citation"]["evidence_id"] in json.dumps(first)
                assert any(str(block) in json.dumps(e) for e in first)
                assert text in json.dumps(first, ensure_ascii=False)
                assert text in json.dumps(ask("그 이유는?"), ensure_ascii=False)
                old = store.search("시험 문서", audience=frozenset({"aolda-members"}))[0]
                title = "수정된 문서 제목"
                synchronize("full", state, notion, store)
                renamed = member_map()
                assert {n["id"]: n["label"] for n in renamed["nodes"]}[document_id] == title
                assert renamed["generation"] != graph["generation"]
                assert renamed["bindings"][0]["citation"] == binding["citation"]

                text = "수정된 원문입니다."
                assert run_sync()["published"] == 1
                assert store.resolve(old, audience=frozenset({"aolda-members"})) is None
                assert text in json.dumps(ask("시험 문서"), ensure_ascii=False)
                status = "In progress"
                assert run_sync()["withdrawn"] == 1
                assert document_id not in {node["id"] for node in member_map()["nodes"]}
                assert any(e["payload"].get("status") == "no_results" for e in ask("시험 문서"))
    finally:
        request("DELETE", endpoint)
