import asyncio
import json
from urllib.parse import urlencode
from uuid import UUID

import pytest

from aims_agent.app import create_app
from aims_agent.knowledge import AuthContext, KnowledgeFailure
from aims_agent.member_graph import LIBRARY, MemberGraph, Organization, project_key
from aims_agent.member_retrieval import MEMBER_POLICY, member_authenticator
from http_helpers import Exchange
from test_member_retrieval import BLOCK, ORIGIN, OWNER, PAGE, SECRET, Store
from test_retrieval_http import ask, new_thread

MEMBER = AuthContext("member", frozenset(), policy_revision=MEMBER_POLICY, audience=frozenset({"aolda-members"}))
LEADS = AuthContext("lead", frozenset(), policy_revision=MEMBER_POLICY,
                    audience=frozenset({"aolda-members", "aolda-leads"}))
BLOG = "dddddddd-dddd-4ddd-8ddd-ddddddddd001"  # 개발팀 / 프로젝트 보드 in the shipped organization
INFRA = "dddddddd-dddd-4ddd-8ddd-ddddddddd002"


def acc(name="ACC"):
    return project_key("projects", name)


def listing(name="ACC"):
    """A development project's documents, newest first (the project itself opens on its facets)."""
    return "docs:" + acc(name)


def document(page=PAGE, project="AIMS", recorded="2026-11-01", title="배포 절차", **extra):
    doc = {"page_id": page, "revision": "abcd", "title": title, "first_locator": {
        "block_id": BLOCK, "start": 7, "end": 7 + len("선정한 근거입니다."),
    }, "project": project, "status": "Done", "recorded": recorded, "source": BLOG,
        "audience": ["aolda-members"]}
    return {key: value for key, value in {**doc, **extra}.items() if value is not None}


def project_documents(project, count, start=0):
    # Newer documents get later dates, so the newest is the last one created.
    return [document(str(UUID(int=start + n)), project, f"2025-{1 + n // 28:02d}-{1 + n % 28:02d}",
                     f"{project} 기록 {n}") for n in range(count)]


class DocumentStore(Store):
    def __init__(self, pages):
        super().__init__()
        self.pages = pages

    def catalog(self):
        return [dict(doc) for doc in self.pages]

    def manifest(self, page_id, audience):
        return next((dict(doc) for doc in self.pages if doc["page_id"] == page_id
                     and not audience.isdisjoint(doc.get("audience") or ())), None)

    def project_nodes(self, project, audience=None):
        return [dict(node) for node in getattr(self, "nodes", []) if node["project"] == project
                and (audience is None or not audience.isdisjoint(node["audience"]))]


def page(store, graph=None, member=MEMBER, **view):
    graph = graph or MemberGraph(store, catalog_seconds=0)
    return asyncio.run(graph.graph_page(member, **view))


def documents_of(graph):
    return [node for node in graph.nodes if node.kind == "document"]


def labels(graph, kind="project"):
    return [node.label for node in graph.nodes if node.kind == kind]


def test_project_name_search_across_visible_workspaces():
    store = DocumentStore([
        document(str(UUID(int=index)), project=project, **extra)
        for index, (project, extra) in enumerate([
            ("AIMS 작업일지", {}), ("AAIMS", {}), ("AIMS", {}), ("AIMS", {"source": INFRA}),
            ("AIMS 비공개", {"audience": ["aolda-leads"]}), (None, {"title": "AIMS 문서"}),
            ("검색 개선", {}), ("긴" * 100 + " PC 검색기록", {}), ("긴" * 100 + " 모바일 검색기록", {}),
        ], 100)
    ])
    graph, limit = page(store, project_query="  aims  ")
    assert labels(graph) == ["AIMS", "AIMS", "AIMS 작업일지", "AAIMS"]
    assert not documents_of(graph) and not graph.bindings and limit is None
    same_name = {node.id for node in graph.nodes if node.kind == "project" and node.label == "AIMS"}
    assert {edge.source for edge in graph.edges if edge.target in same_name} == {
        "board:projects", "board:infra-issues"
    }
    assert labels(page(store, project_query="검색   개선")[0]) == ["검색 개선"]
    long_results = [node for node in page(store, project_query="검색기록")[0].nodes if node.kind == "project"]
    assert {node.summary for node in long_results} == {"긴" * 100 + " PC 검색기록", "긴" * 100 + " 모바일 검색기록"}
    assert {node.id for node in long_results} == {acc(node.summary) for node in long_results}
    assert not labels(page(store, project_query="AIMS 문서")[0])
    assert not labels(page(store, project_query="비공개")[0])
    assert labels(page(store, member=LEADS, project_query="비공개")[0]) == ["AIMS 비공개"]


def test_project_name_search_keeps_an_exact_match_when_results_are_limited():
    store = DocumentStore([document(str(UUID(int=index)), project=f"공통 프로젝트 {index}")
                           for index in range(1, 62)] + [document(project="프로젝트")])
    graph, limit = page(store, project_query="프로젝트")
    assert limit == "limited" and len(labels(graph)) == 40
    assert labels(graph)[0] == "프로젝트"
    assert labels(page(store, project_query="공통 프로젝트 61")[0]) == ["공통 프로젝트 61"]


def test_overview_is_the_organization_with_workspace_counts():
    store = DocumentStore([*project_documents("ACC", 233), *project_documents("AISE", 71, 1000),
                           document(str(UUID(int=5000)), project=None, title="미분류 메모", source=None)])
    graph, cursor = page(store)
    assert cursor is None and not documents_of(graph) and not graph.bindings and not labels(graph)
    nodes = {node.id: node for node in graph.nodes}
    assert nodes[LIBRARY].label == "Aolda" and nodes[LIBRARY].summary == "조직 5개 · 문서 305건"
    assert [nodes["dept:" + d].label for d in ("dev", "infra", "ops", "exec", "design")] == [
        "개발팀", "인프라팀", "운영지원팀", "임원진", "디자인팀"]
    # Documents without a data source belong to the project board, the only collected source so far.
    assert nodes["board:projects"].summary == "프로젝트 · 스터디 · 기술 자료 · 문서 305건"
    assert nodes["board:infra-issues"].summary == "인프라 블로깅 · 문서 0건"
    assert nodes["board:ops-meetings"].summary == "활동 · 홍보 · 운영 · 아직 연결하지 않은 자료"
    assert nodes["dept:dev"].summary == "활동 공간 1개 · 문서 305건"
    assert {(e.source, e.target) for e in graph.edges} >= {(LIBRARY, "dept:dev"), ("dept:dev", "board:projects")}


def test_selection_scope_covers_the_readers_pages_of_the_current_library():
    store = DocumentStore([*project_documents("ACC", 2), *project_documents("AISE", 1, 100),
                           document(str(UUID(int=900)), audience=["aolda-leads"])])
    graph = MemberGraph(store, catalog_seconds=0)
    generation = asyncio.run(graph.graph_snapshot(MEMBER)).generation
    pages = asyncio.run(graph.scope_pages(MEMBER, acc(), generation))
    assert sorted(pages) == sorted(doc["page_id"] for doc in project_documents("ACC", 2))
    assert len(asyncio.run(graph.scope_pages(MEMBER, "board:projects", generation))) == 3  # not the leads' page
    assert asyncio.run(graph.scope_pages(MEMBER, acc(), "notion-older")) is None
    assert asyncio.run(graph.scope_pages(MEMBER, acc(), generation, "another-dataset")) is None
    assert asyncio.run(graph.scope_pages(MEMBER, "aims-notion-library", generation)) is None


def test_titles_offered_after_no_answer_follow_the_current_audience():
    store = DocumentStore([document(str(UUID(int=1)), title="공개 회의"),
                           document(str(UUID(int=2)), title="임원 회의", audience=["aolda-leads"])])
    graph = MemberGraph(store, catalog_seconds=600)
    pages = (str(UUID(int=2)), str(UUID(int=1)), str(UUID(int=3)))
    assert asyncio.run(graph.titles(MEMBER, pages)) == [(str(UUID(int=1)), "공개 회의")]
    assert [title for _, title in asyncio.run(graph.titles(LEADS, pages))] == ["임원 회의", "공개 회의"]


def test_connected_workspaces_take_their_own_documents_and_ungrouped_label():
    design = "dddddddd-dddd-4ddd-8ddd-ddddddddd003"
    store = DocumentStore([document(str(UUID(int=1)), project="모니터링", source=INFRA),
                           document(str(UUID(int=2)), project=None, source=design, title="로고 개편")])
    infra, _ = page(store, expand="board:infra-issues")
    assert labels(infra) == ["모니터링"]
    board, _ = page(store, expand="board:design-board")
    assert labels(board) == ["디자인 프로젝트"]
    opened, _ = page(store, expand=project_key("design-board", None))
    assert [node.summary.split(" · ")[0] for node in documents_of(opened)] == ["디자인 프로젝트"]
    projects, _ = page(store, expand="board:projects")
    assert labels(projects) == []


def test_workspace_lists_its_projects():
    store = DocumentStore([*project_documents("ACC", 3), *project_documents("AISE", 2, 100),
                           document(str(UUID(int=5000)), project=None, source=None)])
    graph, cursor = page(store, expand="board:projects")
    assert cursor is None and labels(graph) == ["ACC", "AISE", "프로젝트 미지정"]
    projects = {node.label: node for node in graph.nodes if node.kind == "project"}
    assert projects["ACC"].summary == "문서 3건 · 최근 기록 2025-01-03"
    assert {e.source for e in graph.edges if e.type == "includes"} == {"board:projects"}
    overview, _ = page(store)
    assert page(store, expand="board:infra-issues")[0].nodes == overview.nodes
    assert page(store, expand="board:unknown")[0] == overview


def test_workspace_keeps_within_the_node_limit_for_many_projects():
    store = DocumentStore([document(str(UUID(int=n)), project=f"P{n:03d}") for n in range(150)])
    graph, _ = page(store, expand="board:projects")
    assert len(graph.nodes) == 100


def test_project_opens_newest_documents_sixty_at_a_time():
    documents = project_documents("ACC", 233)
    store = DocumentStore([*documents, *project_documents("AISE", 3, 1000)])
    newest = sorted(documents, key=lambda doc: doc["recorded"], reverse=True)
    seen = []
    cursor = None
    for expected in (60, 60, 60, 53):
        graph, cursor = page(store, expand=listing(), cursor=cursor)
        docs = documents_of(graph)
        # The organization (11), the project and its six facets stay on every page.
        assert len(docs) == expected and len(graph.nodes) == expected + 18
        assert {edge.source for edge in graph.edges if edge.type == "contains"} == {acc()}
        assert len(graph.model_dump_json().encode()) < 131072
        seen += [node.id for node in docs]
    assert cursor is None
    assert seen == ["notion:" + doc["page_id"] for doc in newest]
    first = documents_of(page(store, expand=listing())[0])[0]
    assert first.summary == f"ACC · {newest[0]['recorded']} · Done"


def test_record_times_in_different_zones_sort_by_the_actual_moment():
    early = document(str(UUID(int=1)), recorded="2026-11-01T09:00:00+09:00", title="한국 시각 9시")
    late = document(str(UUID(int=2)), recorded="2026-11-01T01:00:00Z", title="UTC 1시")
    graph, _ = page(DocumentStore([early, late]), expand="docs:" + project_key("projects", "AIMS"))
    assert [node.label for node in documents_of(graph)] == ["UTC 1시", "한국 시각 9시"]


def test_same_project_name_in_two_workspaces_and_long_names_stay_apart():
    organization = Organization.load()
    store = DocumentStore([document(str(UUID(int=1)), project="가" * 150 + "A"),
                           document(str(UUID(int=2)), project="가" * 150 + "B")])
    graph, _ = page(store, graph=MemberGraph(store, catalog_seconds=0, organization=organization),
                    expand="board:projects")
    assert len(labels(graph)) == 2
    assert project_key("projects", "ACC") != project_key("infra-issues", "ACC")


def test_document_summary_carries_the_body_preview():
    store = DocumentStore([document(title="0315 회의", preview="배포 일정과 담당을 정했다.")])
    graph, _ = page(store, expand="docs:" + project_key("projects", "AIMS"))
    doc, = documents_of(graph)
    assert doc.summary == "AIMS · 2026-11-01 · Done — 배포 일정과 담당을 정했다."


def test_unknown_project_and_legacy_manifests():
    legacy = {"page_id": PAGE, "revision": "old", "audience": ["aolda-members"]}
    store = DocumentStore([legacy, *project_documents("ACC", 2, 100)])
    overview, _ = page(store)
    assert page(store, expand="project:unknown")[0] == overview
    graph, _ = page(store, expand="docs:" + project_key("projects", None))
    doc, = documents_of(graph)
    assert doc.label.startswith("제목 없는 문서") and doc.summary == "프로젝트 미지정"
    assert not graph.bindings


def test_title_search_places_matches_under_their_projects_and_pages():
    store = DocumentStore([*project_documents("ACC", 50), *project_documents("AMS", 50, 1000)])
    graph, cursor = page(store, query="기록 1")
    # "기록 1", "기록 10"~"기록 19" in both projects.
    assert len(documents_of(graph)) == 22 and cursor is None
    assert labels(graph) == ["ACC", "AMS"]
    graph, cursor = page(store, query="기록")
    assert len(documents_of(graph)) == 40 and cursor is not None
    assert len(graph.nodes) <= 100


def test_document_view_opens_the_page_that_contains_it():
    documents = project_documents("ACC", 233)
    newest = sorted(documents, key=lambda doc: doc["recorded"], reverse=True)
    store = DocumentStore(documents)
    target = newest[150]
    graph, cursor = page(store, page_id=target["page_id"], source_version="abcd")
    assert [node.id for node in documents_of(graph)] == ["notion:" + doc["page_id"] for doc in newest[120:180]]
    assert cursor == newest[180]["page_id"]
    overview, _ = page(store)
    assert page(store, page_id=target["page_id"], source_version="other")[0] == overview
    assert page(store, page_id=str(UUID(int=99999)))[0] == overview


def test_document_newer_than_the_cached_list_refreshes_it():
    store = DocumentStore([document(), *project_documents("ACC", 2, 100)])
    graph = MemberGraph(store, catalog_seconds=600)
    before = asyncio.run(graph.graph_snapshot(MEMBER)).generation
    # The document moves to a project the cached list has never seen, with a new revision.
    store.pages[0] = document(project="새 프로젝트", revision="efgh")
    opened, _ = page(store, graph=graph, page_id=PAGE, source_version="efgh")
    assert "새 프로젝트" in labels(opened) and opened.generation != before
    assert asyncio.run(graph.graph_snapshot(MEMBER)).generation == opened.generation


def test_document_view_keeps_the_document_when_the_page_shrinks(monkeypatch):
    import aims_agent.member_graph as member_graph
    monkeypatch.setattr(member_graph, "_BYTE_BUDGET", 30_000)
    rows = [document(str(UUID(int=n)), project="ACC", recorded=f"2025-01-{1 + n % 28:02d}T{n % 24:02d}:00:00",
                     title="\U0001F600" * 100) for n in range(60)]
    newest = sorted(rows, key=lambda doc: doc["recorded"], reverse=True)
    target = newest[59]["page_id"]
    graph, _ = page(DocumentStore(rows), page_id=target)
    assert "notion:" + target in {node.id for node in documents_of(graph)}


def test_unknown_cursor_is_an_error_not_a_different_page():
    store = DocumentStore(project_documents("ACC", 70))
    with pytest.raises(KnowledgeFailure):
        page(store, expand=listing(), cursor=str(UUID(int=99999)))


def test_titles_cannot_overflow_browser_response_byte_limit():
    rows = [document(str(UUID(int=n)), project="가" * 100, title="\x00" * 40 + "사내\n문서" + "가" * 60,
                     revision="a" * 100, status="상" * 100) for n in range(70)]
    graph, _ = page(DocumentStore(rows), expand="docs:" + project_key("projects", "가" * 100))
    assert all(node.label.isprintable() for node in graph.nodes)
    assert len(graph.model_dump_json().encode()) <= 131072


def test_catalog_is_cached_briefly():
    store = DocumentStore([document()])
    graph = MemberGraph(store, catalog_seconds=60)
    before = asyncio.run(graph.graph_snapshot(MEMBER)).generation
    store.pages = [document(title="바뀐 제목")]
    assert asyncio.run(graph.graph_snapshot(MEMBER)).generation == before
    assert asyncio.run(MemberGraph(store, catalog_seconds=0).graph_snapshot(MEMBER)).generation != before


def test_organization_file_is_validated(tmp_path):
    path = tmp_path / "organization.json"
    good = {"root": "Aolda", "unlabelled_board": "a", "departments": [
        {"id": "dev", "label": "개발팀", "boards": [{"id": "a", "label": "A", "summary": "s", "sources": [BLOG]}]},
        {"id": "infra", "label": "인프라팀", "boards": [{"id": "b", "label": "B", "summary": "s", "sources": [INFRA]}]}]}
    path.write_text(json.dumps(good), encoding="utf-8")
    organization = Organization.load(path)
    assert organization.board_of(INFRA).id == "b" and organization.board_of(None).id == "a"
    for broken in ({**good, "unlabelled_board": "zzz"},
                   {**good, "departments": [good["departments"][0], {**good["departments"][1], "boards": [
                       {"id": "b", "label": "B", "summary": "s", "sources": [BLOG]}]}]}):
        path.write_text(json.dumps(broken), encoding="utf-8")
        with pytest.raises(ValueError):
            Organization.load(path)


def test_member_question_matches_map_generation_source_and_authorization():
    async def scenario():
        store = DocumentStore([document()])
        app = create_app(member_store=store, graph=MemberGraph(store, catalog_seconds=0),
                         authenticate=member_authenticator(SECRET, ORIGIN))
        async with app.router.lifespan_context(app):
            async def read(graph_id, headers, **params):
                exchange = Exchange(app, path="/experimental/graph", method="GET", raw=b"", headers=headers)
                exchange.scope["query_string"] = urlencode({"thread_id": graph_id, **params}).encode()
                return await exchange.start().wait()
            assert (await read("aims-member-map", ())).status == 401
            assert (await read("synthetic-thread", OWNER)).status == 404
            thread = await new_thread(app, headers=OWNER)
            assert (await read(thread, OWNER)).status == 404
            result = await read("aims-member-map", OWNER)
            assert result.status == 200
            overview = json.loads(result.body)
            projects = await read("aims-member-map", OWNER, project_query="aim")
            assert projects.status == 200 and projects.headers[b"x-aims-graph-project-search"] == b"complete"
            assert [node["label"] for node in json.loads(projects.body)["nodes"] if node["kind"] == "project"] == ["AIMS"]
            assert (await read("aims-member-map", (), project_query="aim")).status == 401
            assert (await read("aims-member-map", OWNER, project_query=" ")).status == 422
            assert (await read("aims-member-map", OWNER, project_query="aim", document_query="배포")).status == 422
            key = project_key("projects", "AIMS")
            opened = json.loads((await read("aims-member-map", OWNER, expand="docs:" + key)).body)
            assert opened["generation"] == overview["generation"]
            for question in ("문서가 무엇인가요?", "그 이유는?"):
                reply = await ask(app, thread, question, headers=OWNER).wait()
                answer = next(e.payload for e in reply.events if e.type == "answer.started")
                assert answer["generation"] == overview["generation"]
                assert answer["citations"] == [opened["bindings"][0]["citation"]]
                assert reply.events[-1].payload["outcome"] == "answered"
            # Every document stays searchable when its project is not opened.
            store.pages = [*project_documents("ACC", 120), document()]
            reply = await ask(app, thread, "문서를 다시 확인해 주세요.", headers=OWNER).wait()
            answer = next(e.payload for e in reply.events if e.type == "answer.started")
            graph = json.loads((await read("aims-member-map", OWNER)).body)
            assert answer["generation"] == graph["generation"] and answer["citations"][0]["source_id"] == "notion:" + PAGE
            assert (await read("aims-member-map", (), document_query="배포")).status == 401
            search = await read("aims-member-map", OWNER, document_query="배포")
            assert search.status == 200
            assert [n["id"] for n in json.loads(search.body)["nodes"] if n["kind"] == "document"] == ["notion:" + PAGE]
            board = json.loads((await read("aims-member-map", OWNER, expand="board:projects")).body)
            assert {n["label"] for n in board["nodes"] if n["kind"] == "project"} == {"ACC", "AIMS"}
            first = await read("aims-member-map", OWNER, expand=listing())
            cursor = dict(first.headers)[b"x-aims-graph-next-document"].decode()
            more = await read("aims-member-map", OWNER, expand=listing(), document_cursor=cursor)
            assert more.status == 200 and len(json.loads(more.body)["nodes"]) == 78
            assert (await read("aims-member-map", OWNER, expand=listing(),
                               document_cursor=str(UUID(int=99999)))).status == 503
            focused = await read("aims-member-map", OWNER, document_id=PAGE,
                                 source_version=answer["citations"][0]["source_version"])
            assert focused.status == 200
            assert json.loads(focused.body)["bindings"][0]["citation"] == answer["citations"][0]
            stale = await read("aims-member-map", OWNER, document_id=PAGE, source_version="other")
            assert stale.status == 200 and not any(n["kind"] == "document" for n in json.loads(stale.body)["nodes"])
            for invalid in ({"document_query": "배포", "document_id": PAGE}, {"expand": key, "document_id": PAGE},
                            {"expand": key, "document_query": "배포"}, {"document_cursor": PAGE},
                            {"expand": "프로젝트"}):
                assert (await read("aims-member-map", OWNER, **invalid)).status == 422
    asyncio.run(scenario())


def test_source_withdrawal_during_graph_read_aborts_answer():
    class WithdrawingStore(DocumentStore):
        def catalog(self):
            self.outcome = "withdrawn"
            return super().catalog()

    async def scenario():
        store = WithdrawingStore([document()])
        app = create_app(member_store=store, graph=MemberGraph(store), authenticate=member_authenticator(SECRET, ORIGIN))
        async with app.router.lifespan_context(app):
            thread = await new_thread(app, headers=OWNER)
            reply = await ask(app, thread, "문서 조회", headers=OWNER).wait()
            assert reply.events[-1].payload["code"] == "invalid_provenance"
            assert not any(e.type == "answer.started" for e in reply.events)
    asyncio.run(scenario())


def test_document_withdrawn_while_the_list_refreshes_is_not_shown():
    store = DocumentStore([document(), *project_documents("ACC", 2, 100)])
    graph = MemberGraph(store, catalog_seconds=600)
    asyncio.run(graph.graph_snapshot(MEMBER))
    # The citation names a newer revision, then the page is withdrawn before the list is re-read.
    store.manifest = lambda page_id, audience: dict(document(revision="efgh"))
    store.pages = project_documents("ACC", 2, 100)
    opened, _ = page(store, graph=graph, page_id=PAGE, source_version="efgh")
    assert not documents_of(opened)
    assert opened.generation == asyncio.run(graph.graph_snapshot(MEMBER)).generation


def test_pages_shrink_to_fit_the_wire_and_continue_with_a_cursor(monkeypatch):
    import aims_agent.member_graph as member_graph
    monkeypatch.setattr(member_graph, "_BYTE_BUDGET", 40_000)
    rows = [document(str(UUID(int=n)), project=f"{n:03d}" + "\U0001F600" * 97, title="\U0001F600" * 100,
                     revision="a" * 100, status="\U0001F600" * 100) for n in range(80)]
    store = DocumentStore(rows)
    graph, cursor = page(store, query="\U0001F600")
    assert cursor is not None and 0 < len(documents_of(graph)) < 40
    assert len(graph.nodes) <= 100 and len(graph.model_dump_json().encode()) <= 40_000
    seen = {n.id for n in documents_of(graph)}
    while cursor is not None:
        graph, cursor = page(store, query="\U0001F600", cursor=cursor)
        seen |= {n.id for n in documents_of(graph)}
    assert len(seen) == 80


def test_organization_sources_are_normalized_like_ingestion(tmp_path):
    path = tmp_path / "organization.json"
    path.write_text(json.dumps({"root": "Aolda", "unlabelled_board": "a", "departments": [
        {"id": "dev", "label": "개발팀", "boards": [{"id": "a", "label": "A", "summary": "s", "sources": [BLOG]}]},
        {"id": "infra", "label": "인프라팀", "boards": [{"id": "b", "label": "B", "summary": "s",
                                                         "sources": [INFRA.replace("-", "").upper()]}]}]}), encoding="utf-8")
    assert Organization.load(path).board_of(INFRA).id == "b"
    path.write_text(json.dumps({"root": "Aolda", "unlabelled_board": "a", "departments": [
        {"id": "dev", "label": "개발팀", "boards": [{"id": "a", "label": "A", "summary": "s", "sources": BLOG}]}]}),
        encoding="utf-8")
    with pytest.raises(ValueError):
        Organization.load(path)


def test_members_of_different_groups_see_different_maps_and_nothing_of_the_other():
    shared = project_documents("ACC", 3)
    private = [dict(doc, audience=["aolda-leads"]) for doc in project_documents("임원 회의", 2, 500)]
    legacy = dict(document(str(UUID(int=900)), project="ACC"))
    del legacy["audience"]
    store = DocumentStore([*shared, *private, legacy])
    member, _ = page(store, expand="board:projects")
    lead, _ = page(store, member=LEADS, expand="board:projects")
    assert labels(member) == ["ACC"] and labels(lead) == ["ACC", "임원 회의"]
    assert page(store)[0].nodes[0].summary == "조직 5개 · 문서 3건"
    assert member.generation != lead.generation
    hidden = private[0]["page_id"]
    # A page outside the reader's groups answers exactly like a page that does not exist.
    assert page(store, expand="docs:" + project_key("projects", "임원 회의")) == page(store, expand="project:unknown")
    assert page(store, page_id=hidden) == page(store, page_id=str(UUID(int=99999)))
    assert page(store, query="임원") == page(store, query="없는 제목")
    assert len(documents_of(page(store, member=LEADS, query="임원")[0])) == 2
    # Records written before audiences existed are visible to nobody until ingestion fills them.
    shown = documents_of(page(store, member=LEADS, expand=listing())[0])
    assert all("notion:" + legacy["page_id"] != node.id for node in shown) and len(shown) == 3
    nobody = AuthContext("x", frozenset(), policy_revision=MEMBER_POLICY)
    assert page(store, member=nobody)[0].nodes[0].summary == "조직 5개 · 문서 0건"


def test_roster_assigns_groups_and_defaults(tmp_path):
    from aims_agent.member_retrieval import MemberRoster
    path = tmp_path / "roster.json"
    path.write_text(json.dumps({"default": ["aolda-members"], "members": {"lead@aolda": ["aolda-members", "aolda-leads"]}}))
    roster = MemberRoster.from_file(path)
    assert roster.groups("lead@aolda") == {"aolda-members", "aolda-leads"}
    assert roster.groups("someone") == {"aolda-members"}
    for broken in ({"default": "aolda-members"}, {"members": {"a b": ["x"]}}, {"default": ["Upper"]}, {"extra": []}, []):
        path.write_text(json.dumps(broken))
        with pytest.raises(ValueError):
            MemberRoster.from_file(path)
    path.write_text('{"members": {"lead": ["aolda-leads"], "lead": ["aolda-members"]}}')
    with pytest.raises(ValueError):
        MemberRoster.from_file(path)


def test_gateway_identity_carries_roster_groups_to_search_and_map():
    from aims_agent.member_retrieval import MemberRoster

    async def scenario():
        store = DocumentStore([*project_documents("ACC", 2), *[dict(doc, audience=["aolda-leads"])
                                                              for doc in project_documents("임원 회의", 1, 500)]])
        roster = MemberRoster(members={"lead-1": frozenset({"aolda-members", "aolda-leads"})})
        app = create_app(member_store=store, graph=MemberGraph(store, catalog_seconds=0),
                         authenticate=member_authenticator(SECRET, ORIGIN, roster))
        lead = ((b"x-aims-member-id", b"lead-1"), OWNER[1])
        async with app.router.lifespan_context(app):
            async def projects(headers):
                exchange = Exchange(app, path="/experimental/graph", method="GET", raw=b"", headers=headers)
                exchange.scope["query_string"] = urlencode({"thread_id": "aims-member-map",
                                                            "expand": "board:projects"}).encode()
                body = json.loads((await exchange.start().wait()).body)
                return [n["label"] for n in body["nodes"] if n["kind"] == "project"]
            assert await projects(OWNER) == ["ACC"]
            assert await projects(lead) == ["ACC", "임원 회의"]
            for headers, groups in ((OWNER, {"aolda-members"}), (lead, {"aolda-members", "aolda-leads"})):
                thread = await new_thread(app, headers=headers)
                await ask(app, thread, "문서가 무엇인가요?", headers=headers).wait()
                assert store.audiences[-1] == groups
    asyncio.run(scenario())
