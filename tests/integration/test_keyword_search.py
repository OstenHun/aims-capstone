"""Opt-in check of the keyword side collection against disposable collections on a loopback Qdrant.

The fake embedding service gives every question containing "질문" a vector unrelated to every document, so
meaning search finds nothing above the score floor and only keywords can reach a document.
"""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from threading import Thread
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest

MEMBERS = frozenset({"aolda-members"})


def request(method, url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    with urlopen(Request(url, data=data, method=method, headers={"Content-Type": "application/json"}),
                 timeout=5) as response:
        return json.load(response)


@contextmanager
def embeddings():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            vectors = [[0., 0., 1.] if "질문" in text else [0., 1., 0.] if "Ceph" in text else [1., 0., 0.]
                       for text in body["input"]]
            data = json.dumps({"model": body["model"], "data": [
                {"index": i, "embedding": vector} for i, vector in enumerate(vectors)]}).encode()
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


@pytest.fixture
def stores():
    base = os.getenv("AIMS_TEST_QDRANT")
    if not base:
        pytest.skip("Set AIMS_TEST_QDRANT to an isolated loopback Qdrant")
    assert urlsplit(base).hostname in ("localhost", "127.0.0.1", "::1")
    from aims_agent.qdrant_store import QdrantStore

    main, side = "aims_test_" + uuid4().hex, "aims_test_kw_" + uuid4().hex
    request("PUT", f"{base}/collections/{main}", {"vectors": {"size": 3, "distance": "Cosine"}})
    request("PUT", f"{base}/collections/{side}", {"vectors": {}, "sparse_vectors": {"keywords": {"modifier": "idf"}}})
    try:
        with embeddings() as url:
            env = {"QDRANT_URL": base, "QDRANT_COLLECTION": main, "AIMS_EMBEDDING_URL": url,
                   "AIMS_EMBEDDING_MODEL": "test-encoder", "AIMS_EMBEDDING_DIMENSIONS": "3",
                   "AIMS_QDRANT_MIN_SCORE": "0.5"}
            plain = QdrantStore.from_env(env)
            keyed = QdrantStore.from_env({**env, "QDRANT_KEYWORD_COLLECTION": side})
            yield plain, keyed, f"{base}/collections/{side}"
    finally:
        for name in (main, side):
            request("DELETE", f"{base}/collections/{name}")


def chunk(text, order, heading=""):
    from aims_agent.qdrant_store import Chunk

    block = str(uuid4())
    return Chunk(block, 0, text, f"https://www.notion.so/x#{block}", order=order, heading=heading)


def keyword_points(side, page):
    return request("POST", f"{side}/points/scroll", {
        "filter": {"must": [{"key": "page_id", "match": {"value": page}}]},
        "limit": 100, "with_payload": True, "with_vector": True})["result"]["points"]


def test_keywords_reach_what_meaning_misses_and_follow_the_page(stores):
    plain, keyed, side = stores
    keyed.check()
    ceph, other = str(uuid4()), str(uuid4())
    keyed.publish(ceph, "r1", [chunk("노드 하나가 죽어서 microCeph를 복구했다.", 0, "장애")],
                  title="테스트 서버 Ceph 복구", audience=["aolda-members"])
    keyed.publish(other, "r1", [chunk("회의 시간을 정했다.", 0)], title="주간 회의", audience=["aolda-members"])

    # Meaning alone finds nothing above the floor; the keyword collection finds the Ceph page by its title.
    assert plain.search("질문 ceph 복구", audience=MEMBERS, limit=8) == []
    hits = keyed.search("질문 ceph 복구", audience=MEMBERS, limit=8)
    assert [hit.page_id for hit in hits] == [ceph]
    assert hits[0].chunk.text == "노드 하나가 죽어서 microCeph를 복구했다."
    assert hits[0].title == "테스트 서버 Ceph 복구"  # read from the manifest, for the model
    assert keyword_points(side, ceph)[0]["payload"]["place"] == "테스트 서버 Ceph 복구 > 장애"

    # A renamed page gets its place line rewritten without a new revision.
    block = chunk("노드 하나가 죽어서 microCeph를 복구했다.", 0, "장애")
    keyed.publish(ceph, "r2", [block], title="테스트 서버 Ceph 복구", audience=["aolda-members"])
    keyed.publish(ceph, "r2", [block], title="스토리지 복구 기록", audience=["aolda-members"])
    # The title the model read is checked again before publishing.
    assert keyed.resolve_all(hits, audience=MEMBERS) is False  # republished as r2 above
    fresh = keyed.search("질문 ceph 복구", audience=MEMBERS, limit=8)
    assert keyed.resolve_all(fresh, audience=MEMBERS)
    keyed.publish(ceph, "r2", [block], title="스토리지 복구 기록 (정정)", audience=["aolda-members"])
    assert keyed.resolve_all(fresh, audience=MEMBERS) is False  # same revision, renamed
    keyed.publish(ceph, "r2", [block], title="스토리지 복구 기록", audience=["aolda-members"])
    points = keyword_points(side, ceph)
    # The earlier revision's keyword point went with its excerpt.
    assert [point["payload"]["revision"] for point in points] == ["r2"]
    assert points[0]["payload"]["place"] == "스토리지 복구 기록 > 장애"

    # Another audience: the keyword hit is read back from the main collection and dropped.
    keyed.publish(ceph, "r2", [block], title="스토리지 복구 기록", audience=["aolda-leads"])
    assert keyed.search("질문 microceph 복구", audience=MEMBERS, limit=8) == []
    assert [h.page_id for h in keyed.search("질문 microceph 복구", audience=frozenset({"aolda-leads"}), limit=8)] == [ceph]

    # A keyword point left behind by an interrupted run, whose excerpt is gone, is never a hit.
    request("PUT", f"{side}/points?wait=true", {"points": [{"id": str(uuid4()), "vector": points[0]["vector"],
                                                           "payload": {**points[0]["payload"], "audience": ["aolda-members"]}}]})
    assert keyed.search("질문 microceph 복구", audience=MEMBERS, limit=8) == []
    # Nor does such a point, ranked first, take the place of the current excerpt of its document.
    leads = frozenset({"aolda-leads"})
    request("PUT", f"{side}/points?wait=true", {"points": [{"id": str(uuid4()), "vector": points[0]["vector"],
                                                           "payload": {**points[0]["payload"], "revision": "r0"}}]})
    for spread in (False, True):
        assert [h.page_id for h in keyed.search("질문 microceph 복구", audience=leads, limit=1, spread=spread)] == [ceph]

    # Withdrawing a page removes every keyword point of it, strays included.
    keyed.withdraw(ceph)
    assert keyword_points(side, ceph) == []


def test_backfill_and_documents_in_turn(stores):
    plain, keyed, side = stores
    pages = [str(uuid4()) for _ in range(3)]
    # Published before the keyword collection existed: the backfill reads the main collection only.
    plain.publish(pages[0], "r1", [chunk("Ceph OSD 디스크 교체", 0), chunk("Ceph 풀 설정", 1)],
                  title="Ceph 운영", audience=["aolda-members"])
    plain.publish(pages[1], "r1", [chunk("볼륨이 유실되어 복구했다", 0)], title="볼륨 장애", audience=["aolda-members"])
    plain.publish(pages[2], "r1", [chunk("회의록", 0)], title="회의", audience=["aolda-members"])
    assert keyed.backfill_keywords() == {"excerpts": 4, "written": 4, "removed": 0}
    assert keyed.backfill_keywords() == {"excerpts": 4, "written": 0, "removed": 0}
    # A keyword point of a page republished while the backfill ran is swept at its end.
    plain.publish(pages[1], "r2", [chunk("볼륨이 유실되어 다시 복구했다", 0)], title="볼륨 장애", audience=["aolda-members"])
    assert keyed.backfill_keywords() == {"excerpts": 4, "written": 1, "removed": 1}
    # A keyword point of the current revision whose excerpt is gone (a partial restore) is swept too.
    stray, = keyword_points(side, pages[2])
    request("POST", f"{plain.collection_url}/points/delete?wait=true", {"points": [stray["id"]]})
    assert keyed.backfill_keywords() == {"excerpts": 3, "written": 0, "removed": 1}

    # Each query's best document in turn, one excerpt per document.
    hits = keyed.search("질문 장애 이슈", rewrites=("질문 ceph 디스크", "질문 볼륨 유실"), spread=True,
                        audience=MEMBERS, limit=8)
    assert sorted(hit.page_id for hit in hits) == sorted(pages[:2])
    assert len(hits) == len({hit.page_id for hit in hits})
    with pytest.raises(ValueError):
        keyed.search("질문", rewrites=("a", "b", "c", "d"), audience=MEMBERS)
