"""The demo server: made-up records, the facets written from a script, and the same question flow."""
import asyncio
from dataclasses import replace
import json

import pytest

from aims_agent.demo import DEMO_DIR, DemoStore, demo_id, load_demo
from aims_agent.member_graph import Organization
from aims_agent.server import build_app
from http_helpers import Exchange, assert_sequence
from test_retrieval_http import CONVERSATIONS, ask, new_thread

MEMBERS = frozenset({"aolda-members"})
DECISION = demo_id("block", "gpu-meeting-1", "2")  # 0417 회의 > 결정 사항


@pytest.fixture(scope="module")
def demo():
    return load_demo()


def titles(hits):
    return [hit.title for hit in hits]


def test_search_finds_the_deciding_meeting_and_nothing_for_unrelated_questions():
    store = DemoStore.load()
    # The question shares its project's name with every block of that project; the rarer words decide.
    first = store.search("GPU 예약 시스템에서 접속 권한은 어떻게 줘?", audience=MEMBERS)[0]
    assert first.chunk.block_id == DECISION and "SSH 키 등록" in first.chunk.text
    assert titles(store.search("쿠버네티스 인증서 만료되면 어떻게 해?", audience=MEMBERS))[0] == "클러스터 인증서 만료 대응"
    assert store.search("동아리 회비는 얼마야?", audience=MEMBERS) == []
    assert store.search("동아리 회비는 얼마야?", audience=MEMBERS, floor=False) != []
    assert store.search("GPU 예약", audience=frozenset({"someone-else"})) == []


def test_a_question_about_one_document_reads_that_document():
    store = DemoStore.load()
    page = demo_id("page", "gpu-meeting-1")
    question = "이 문서에서 다루는 내용을 알려주세요."
    for scope in ({"page_id": page}, {"page_ids": [page]}):  # a follow-up, and a document chosen on the map
        hits = store.search(question, audience=MEMBERS, **scope)
        assert [(hit.page_id, hit.chunk.order) for hit in hits] == [(page, 0), (page, 1), (page, 2)]
    assert [hit.page_id for hit in store.search("이건 뭐야?", audience=MEMBERS, page_ids=[page])] == [page] * 3
    project = [demo_id("page", key) for key in ("gpu-plan", "gpu-meeting-1")]
    assert store.search(question, audience=MEMBERS, page_ids=project) == []
    assert store.search(question, audience=MEMBERS) == []
    # Another question that finds nothing in the one chosen document goes on to every record.
    ceph = demo_id("page", "infra-ceph")
    for other in ("GPU 예약 시스템에서 접속 권한은 어떻게 줘?", "GPU 예약 시스템에서 접속 권한은 어떻게 줘?\n왜?"):
        assert store.search(other, audience=MEMBERS, page_ids=[ceph]) == []


def test_resolve_and_neighbors_accept_only_unchanged_demo_excerpts():
    store = DemoStore.load()
    hit = store.search("Ceph 장애는 어떻게 복구했어?", audience=MEMBERS)[0]
    assert store.resolve(hit, audience=MEMBERS) == hit
    assert store.resolve(hit, audience=frozenset({"someone-else"})) is None
    stale = replace(hit, revision="other")
    assert store.resolve(stale, audience=MEMBERS) is None
    assert store.neighbors([hit], audience=MEMBERS) and store.neighbors([stale], audience=MEMBERS) == {}


def test_start_writes_every_scripted_facet_and_point(demo):
    store, organization = demo
    script = json.loads((DEMO_DIR / "facets.json").read_text(encoding="utf-8"))["projects"]
    shown = {}
    for node in store._nodes.values():
        if node.get("summary"):
            assert store.project_nodes(node["project"], MEMBERS)
            shown[(node["project_name"], node["facet"])] = [point["label"] for point in node.get("points") or []]
    # Every scripted sentence quotes an excerpt the builder offers, so nothing is left out; the project
    # without a script gets no facet, as when the model finds too little.
    assert shown == {(project, facet): [point["label"] for point in entry.get("points", [])]
                     for project, facets in script.items() for facet, entry in facets.items()}
    # Points whose blocks the builder once left out of the excerpts it offers.
    assert shown[("스터디 매칭 봇", "architecture")] == ["주간 조 발표"]
    assert shown[("동아리 홈페이지", "architecture")] == ["편집 화면"]
    assert len(shown) == 24
    assert organization.example_question == "GPU 예약 시스템에서 접속 권한은 어떻게 줘?"


def test_organization_rejects_a_long_example_question(tmp_path):
    data = json.loads((DEMO_DIR / "organization.json").read_text(encoding="utf-8"))
    data["example_question"] = "가" * 201
    path = tmp_path / "organization.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="example question"):
        Organization.load(path)


def test_demo_server_answers_the_example_question_with_a_citation():
    # The model settings are ignored: building an answerer from this missing approval file would fail.
    app = build_app(demo=True, environ={"AIMS_MEMBER_ANSWER_POLICY": "missing-approval.json"})

    async def scenario():
        async with app.router.lifespan_context(app):
            # The first response gives the browser its visitor cookie; later requests carry it.
            health = await Exchange(app, path="/healthz", method="GET").start().wait()
            assert json.loads(health.body)["retrieval_backend"] == "demo"
            cookie = next(value for name, value in health.messages[0]["headers"] if name == b"set-cookie")
            assert b"HttpOnly" in cookie and b"SameSite=Lax" in cookie
            visitor = ((b"cookie", cookie.split(b";")[0]),)
            other = ((b"cookie", b"aims_demo_visitor=" + b"b" * 32),)
            thread = await new_thread(app, headers=visitor)
            reply = await ask(app, thread, "GPU 예약 시스템에서 접속 권한은 어떻게 줘?", headers=visitor).wait()
            assert_sequence(reply)
            assert reply.events[-1].payload["outcome"] == "answered"
            assert reply.events[2].payload["citations"][0]["locator"]["block_id"] == DECISION
            assert "SSH 키 등록 방식으로 주고" in reply.events[3].payload["text"]
            # Each visitor owns their own conversations; a request without the cookie (as another site's
            # fetch would be, the cookie being SameSite=Lax) is a new visitor.
            assert (await ask(app, thread, "그 이유는?", headers=other).wait()).status == 404
            assert (await ask(app, thread, "그 이유는?").wait()).status == 404
            assert (await ask(app, thread, "그 이유는?", headers=visitor).wait()).status == 200
            # A proxy may change the Host; a same-site request is still served.
            behind = await Exchange(app, path=CONVERSATIONS, raw=b"", headers=visitor + (
                (b"host", b"agent.internal:8001"), (b"origin", b"https://demo.example"))).start().wait()
            assert behind.status == 201
            refused = await Exchange(app, path=CONVERSATIONS, raw=b"",
                                     headers=visitor + ((b"sec-fetch-site", b"cross-site"),)).start().wait()
            assert refused.status in {401, 403}
    asyncio.run(scenario())


def test_demo_cannot_also_read_qdrant():
    with pytest.raises(ValueError, match="made-up records"):
        build_app(demo=True, qdrant=True, environ={})
