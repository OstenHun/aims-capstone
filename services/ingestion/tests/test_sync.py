from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from uuid import UUID

from aims_ingestion.sync import Page, synchronize
from aims_ingestion.notion import Notion

SOURCE, PAGE, BLOCK, NESTED = [str(UUID(int=i)) for i in range(1, 5)]
TIME = "2026-11-20T01:00:00.000Z"


def doc(state="Done", project="AIMS"):
    return Page(PAGE, TIME, project, state, False, SOURCE)


class SyncTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "state.db"
        self.notion = Mock(source_id=SOURCE, project="AIMS", audience=("aolda-members",))
        self.notion.pages.return_value = [doc()]
        self.notion.page.return_value = doc()
        self.notion.chunks.return_value = [
            SimpleNamespace(
                block_id=BLOCK,
                start=0,
                text="원문",
                url="https://www.notion.so/example",
            )
        ]
        self.store = Mock()
        self.store.published_pages.return_value = set()
        self.store.belongs_to_other_source.return_value = False

    def run_job(self, mode="incremental"):
        return synchronize(mode, self.db, self.notion, self.store)

    def test_first_incremental_bootstraps_then_idempotent_and_withdraws_non_done(self):
        self.run_job()
        self.assertIsNone(self.notion.pages.call_args.args[0])
        self.run_job()
        self.assertIsNotNone(self.notion.pages.call_args.args[0])
        self.store.publish.assert_called_once()
        self.notion.pages.return_value = [doc("In progress")]
        self.notion.page.return_value = doc("In progress")
        self.run_job()
        self.store.withdraw.assert_called_once_with(PAGE)

    def test_incremental_reports_edit_to_publication_delay_only_for_new_revisions(self):
        from dataclasses import replace
        from datetime import datetime, timedelta, timezone

        self.run_job()
        edit = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
        self.notion.page.return_value = replace(doc(), edited=edit)
        self.notion.chunks.return_value[0].text = "Updated"
        result = self.run_job()
        self.assertGreaterEqual(result["max_edit_to_publish_seconds"], 60)
        self.assertIsNone(self.run_job()["max_edit_to_publish_seconds"])

    def test_full_detects_disappeared_page_and_content_change_same_edit_minute(self):
        self.run_job()
        prior = self.store.publish.call_args.args[1]
        self.notion.chunks.return_value[0].text = "개정판"
        self.run_job("full")
        self.assertNotEqual(prior, self.store.publish.call_args.args[1])
        self.notion.pages.return_value = []
        self.run_job("full")
        self.store.withdraw.assert_called_once_with(PAGE)

    def test_full_reconciles_store_even_if_checkpoints_or_collection_were_restored(
        self,
    ):
        self.run_job()
        stale = str(UUID(int=99))
        self.store.published_pages.return_value = {stale}
        self.run_job("full")
        self.store.withdraw.assert_called_once_with(stale)
        self.assertEqual(self.store.publish.call_count, 2)

    def test_overlapping_syncs_cannot_publish_in_parallel(self):
        import fcntl

        with open(str(self.db) + ".lock", "w") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            self.assertEqual(self.run_job()["status"], "already_running")
        self.store.publish.assert_not_called()

    def test_daily_full_waits_for_incremental_then_reconciles(self):
        from concurrent.futures import ThreadPoolExecutor, TimeoutError
        import fcntl

        with ThreadPoolExecutor(max_workers=1) as pool:
            with open(str(self.db) + ".lock", "w") as other:
                fcntl.flock(other, fcntl.LOCK_EX)
                job = pool.submit(self.run_job, "full")
                with self.assertRaises(TimeoutError):
                    job.result(timeout=0.1)
            self.assertEqual(job.result(timeout=2)["mode"], "full")
        self.store.published_pages.assert_called_once()

    def test_revision_changed_during_read_retries_without_advancing(self):
        from dataclasses import replace

        self.notion.page.side_effect = [
            doc(),
            replace(doc(), edited="2026-11-20T01:01:00.000Z"),
        ]
        errors = io.StringIO()
        with redirect_stderr(errors), self.assertRaisesRegex(RuntimeError, "edited"):
            self.run_job()
        # Garbage collection may print a ResourceWarning into the same stream; read only the report.
        reports = [json.loads(line) for line in errors.getvalue().splitlines() if line.startswith("{")]
        self.assertEqual(reports, [{"failed": doc().id, "error": "RuntimeError", "status": None}])
        self.store.publish.assert_not_called()
        self.notion.page.side_effect = None
        self.run_job()
        self.store.publish.assert_called_once()
        self.assertIsNone(self.notion.pages.call_args.args[0])

    def test_partial_query_never_withdraws_missing_or_advances_cursor(self):
        self.run_job()
        with sqlite3.connect(self.db) as conn:
            before = conn.execute(
                "select value from state where key='checkpoint'"
            ).fetchone()

        def interrupted():
            raise OSError("network")
            yield

        self.notion.pages.return_value = interrupted()
        with self.assertRaises(OSError):
            self.run_job("full")
        self.store.withdraw.assert_not_called()
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(
                before,
                conn.execute(
                    "select value from state where key='checkpoint'"
                ).fetchone(),
            )

    def test_uncertain_store_write_is_cleaned_after_crash_and_page_removal(self):
        self.store.publish.side_effect = TimeoutError("unknown outcome")
        with self.assertRaises(TimeoutError):
            self.run_job()
        self.notion.pages.return_value = []
        self.run_job("full")
        self.store.withdraw.assert_called_once_with(PAGE)

    def test_page_leaving_scope_during_block_read_is_never_published(self):
        self.notion.page.return_value = doc(project="other")
        self.run_job()
        self.store.publish.assert_not_called()

    def test_incomplete_notion_pagination_fails_closed(self):
        client = Notion("test", SOURCE, "AIMS", SimpleNamespace)
        client.request = Mock(
            return_value={"results": [], "has_more": True, "next_cursor": None}
        )
        with self.assertRaises(ValueError):
            list(client.pages(None))

    def test_title_property_is_independent_of_column_name_and_body_revision(self):
        from dataclasses import replace

        raw = {
            "id": PAGE, "last_edited_time": TIME, "parent": {"data_source_id": SOURCE},
            "properties": {
                "자료명": {"type": "title", "title": [{"plain_text": "배포 "}, {"plain_text": "계획"}]},
                "프로젝트명": {"select": {"name": "AIMS"}}, "Status": {"status": {"name": "Done"}},
            },
        }
        page = Notion._page(raw)
        self.assertEqual(page.title, "배포 계획")
        self.notion.page.return_value = page
        self.run_job()
        version = self.store.publish.call_args.args[1]
        self.assertEqual(self.store.publish.call_args.kwargs["title"], "배포 계획")
        self.notion.page.return_value = replace(page, title="새 제목")
        self.run_job()
        self.assertEqual(self.store.publish.call_args.args[1], version)
        self.assertEqual(self.store.publish.call_args.kwargs["title"], "새 제목")

    def test_property_only_change_republishes_details_with_the_same_body(self):
        from dataclasses import replace

        raw = {
            "id": PAGE, "last_edited_time": TIME, "parent": {"data_source_id": SOURCE},
            "properties": {
                "제목": {"type": "title", "title": [{"plain_text": "회의록"}]},
                "프로젝트명": {"select": {"name": "AIMS"}}, "Status": {"status": {"name": "Done"}},
                "기록일자": {"date": {"start": "2026-11-01"}},
            },
        }
        self.notion.project = None  # whole data source, so a status change keeps the page
        page = Notion._page(raw)
        self.assertEqual(page.details(), {"project": "AIMS", "status": "Done",
                                          "recorded": "2026-11-01", "source": SOURCE})
        self.notion.pages.return_value = [page]
        self.notion.page.return_value = page
        self.run_job()
        version = self.store.publish.call_args.args[1]
        self.assertEqual(self.store.publish.call_args.kwargs,
                         {"title": "회의록", **page.details(), "audience": ["aolda-members"]})
        self.assertEqual(self.run_job()["unchanged"], 1)
        moved = replace(page, recorded="2026-11-02", status="In progress")
        self.notion.page.return_value = moved
        self.store.publish.reset_mock()
        stats = self.run_job()
        self.assertEqual(stats["published"], 1)
        self.assertEqual(self.store.publish.call_args.args[1], version)
        self.assertEqual(self.store.publish.call_args.kwargs["recorded"], "2026-11-02")
        self.assertEqual(self.run_job()["unchanged"], 1)

    def test_existing_checkpoint_from_before_details_republishes_once(self):
        # A state file written by the previous release stores sha256([revision, title]).
        self.run_job()
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE pages SET revision='legacy'")
        self.store.publish.reset_mock()
        self.assertEqual(self.run_job()["published"], 1)
        self.assertEqual(self.store.publish.call_args.kwargs["source"], SOURCE)
        self.assertEqual(self.run_job()["unchanged"], 1)

    def test_full_reconciliation_asks_only_for_this_source(self):
        self.run_job("full")
        self.store.published_pages.assert_called_once_with(source=SOURCE)

    def test_page_moved_to_another_source_is_forgotten_but_not_withdrawn(self):
        self.run_job()
        self.notion.pages.return_value = []
        self.store.belongs_to_other_source.return_value = True
        stats = self.run_job("full")
        self.store.withdraw.assert_not_called()
        self.assertEqual(stats["withdrawn"], 0)
        self.store.belongs_to_other_source.assert_called_with(PAGE, SOURCE)
        with sqlite3.connect(self.db) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM pages WHERE id=?", (PAGE,)).fetchone())

    def test_page_properties_changed_during_block_read_fail_the_page(self):
        from dataclasses import replace

        self.notion.page.side_effect = [doc(), replace(doc(), recorded="2026-01-01")]
        with redirect_stderr(io.StringIO()), self.assertRaises(RuntimeError):
            self.run_job()
        self.store.publish.assert_not_called()

    def test_incremental_query_includes_non_done_and_other_projects(self):
        client = Notion("test", SOURCE, "AIMS", SimpleNamespace)
        client.request = Mock(return_value={"results": [], "has_more": False})
        list(client.pages(TIME))
        query = client.request.call_args.args[2]
        self.assertEqual(
            query["filter"],
            {
                "timestamp": "last_edited_time",
                "last_edited_time": {"on_or_after": TIME},
            },
        )

    def test_whole_source_scope_publishes_any_project_and_status(self):
        self.notion.project = None
        self.notion.pages.return_value = [doc("Not started", "other")]
        self.notion.page.return_value = doc("Not started", "other")
        self.run_job()
        self.store.publish.assert_called_once()
        self.notion.pages.return_value = [doc("In progress", "another")]
        self.notion.page.return_value = doc("In progress", "another")
        self.run_job("full")
        self.store.withdraw.assert_not_called()

    def test_whole_source_scope_keeps_unlisted_page_until_full_reconciliation(self):
        self.notion.project = None
        self.notion.pages.return_value = [doc("Not started", None)]
        self.notion.page.return_value = doc("Not started", None)
        self.run_job()
        self.store.publish.assert_called_once()
        self.notion.pages.return_value = []
        self.run_job()
        self.store.withdraw.assert_not_called()
        self.run_job("full")
        self.store.withdraw.assert_called_once_with(PAGE)

    def test_audience_change_republishes_every_page_at_the_next_full_run(self):
        self.run_job()
        self.assertEqual(self.store.publish.call_args.kwargs["audience"], ["aolda-members"])
        self.assertEqual(self.run_job()["unchanged"], 1)
        self.notion.audience = ("aolda-leads", "aolda-members")
        self.store.publish.reset_mock()
        # Pages not edited in Notion are not in an incremental window; the daily full run covers them.
        self.notion.pages.return_value = []
        self.run_job()
        self.store.publish.assert_not_called()
        self.notion.pages.return_value = [doc()]
        self.assertEqual(self.run_job("full")["published"], 1)
        self.assertEqual(self.store.publish.call_args.kwargs["audience"], ["aolda-leads", "aolda-members"])

    def test_source_audience_setting(self):
        import os
        import sys
        from unittest.mock import patch

        from aims_ingestion import __main__ as cli

        modules = {"aims_agent": Mock(), "aims_agent.qdrant_store": Mock()}

        def audience(**env):
            settings = {"NOTION_TOKEN": "test", "NOTION_DATA_SOURCE_ID": SOURCE, "AIMS_SYNC_DB": str(self.db), **env}
            with (
                patch.dict(os.environ, settings, clear=True),
                patch.dict(sys.modules, modules),
                patch.object(sys, "argv", ["aims_ingestion", "full"]),
                patch.object(cli, "Notion") as notion,
                patch.object(cli, "synchronize", return_value={}),
                patch("builtins.print"),
                patch("sys.stderr"),
            ):
                cli.main()
            return notion.call_args.args[4]

        self.assertEqual(audience(), ["aolda-members"])
        self.assertEqual(audience(AIMS_SOURCE_AUDIENCE="aolda-members, aolda-leads"), ["aolda-members", "aolda-leads"])
        for broken in ("", "Aolda", "a b"):
            with self.subTest(broken=broken), self.assertRaises(SystemExit):
                audience(AIMS_SOURCE_AUDIENCE=broken)
        self.assertEqual(Notion("t", SOURCE, None, SimpleNamespace, ["b", "a", "a"]).audience, ("a", "b"))


    def test_keyword_backfill_holds_the_synchronization_lock(self):
        import fcntl
        import os
        import sys
        from unittest.mock import patch

        from aims_ingestion import __main__ as cli

        held = []

        def backfill():
            # While the backfill writes, a synchronization run cannot take its source's lock.
            with open(self.db.with_suffix(self.db.suffix + ".lock"), "a+b") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    held.append(False)
                except BlockingIOError:
                    held.append(True)
            return {"excerpts": 0, "written": 0, "removed": 0}

        store = Mock()
        store.QdrantStore.from_env.return_value.backfill_keywords.side_effect = backfill
        settings = {"NOTION_DATA_SOURCE_ID": SOURCE, "AIMS_SYNC_DB": str(self.db)}
        with (
            patch.dict(os.environ, settings, clear=True),
            patch.dict(sys.modules, {"aims_agent": Mock(), "aims_agent.qdrant_store": store}),
            patch.object(sys, "argv", ["aims_ingestion", "backfill-keywords"]),
            patch.object(cli, "synchronize") as synchronize,
            patch("builtins.print"),
        ):
            cli.main()
        self.assertEqual(held, [True])
        synchronize.assert_not_called()
    def test_several_sources_run_one_after_another_with_their_own_settings(self):
        import os
        import sys
        from unittest.mock import patch

        from aims_ingestion import __main__ as cli

        modules = {"aims_agent": Mock(), "aims_agent.qdrant_store": Mock()}
        other = "dddddddd-dddd-4ddd-8ddd-ddddddddd002"

        def run(sources, outcomes=None, **env):
            settings = {"NOTION_TOKEN": "test", "NOTION_PAGE_SCOPE": "all",
                        "AIMS_NOTION_SOURCES": json.dumps(sources), **env}
            with (
                patch.dict(os.environ, settings, clear=True),
                patch.dict(sys.modules, modules),
                patch.object(sys, "argv", ["aims_ingestion", "incremental"]),
                patch.object(cli, "Notion") as notion,
                patch.object(cli, "synchronize", side_effect=outcomes or (lambda *a: {})) as sync,
                patch("builtins.print"),
                patch("sys.stderr"),
            ):
                try:
                    cli.main()
                    code = 0
                except SystemExit as exc:
                    code = exc.code
            return code, notion, sync

        state = str(self.db.parent)
        sources = [{"id": SOURCE, "state": f"{state}/sync.sqlite"},
                   {"id": other, "state": f"{state}/infra.sqlite", "audience": "aolda-members",
                    "project_property": "분류"}]
        code, notion, sync = run(sources)
        self.assertEqual(code, 0)
        self.assertEqual([call.args[1] for call in sync.call_args_list], [f"{state}/sync.sqlite", f"{state}/infra.sqlite"])
        self.assertEqual(notion.call_args_list[0].args[1:], (SOURCE, None, notion.call_args_list[0].args[3],
                                                             ["aolda-members"], "프로젝트명", "기록일자"))
        self.assertEqual(notion.call_args_list[1].args[5], "분류")
        # A failing source is reported, the next one still runs, and the job fails.
        code, _, sync = run(sources, outcomes=[RuntimeError("boom"), {}])
        self.assertEqual((code, sync.call_count), (1, 2))
        # So does a source whose client cannot be built, such as a malformed ID.
        bad = [{"id": "not-a-uuid", "state": f"{state}/bad.sqlite"}, sources[1]]
        with self.assertRaises(ValueError):
            from aims_ingestion.__main__ import _sources
            _sources({"AIMS_NOTION_SOURCES": json.dumps(bad)})
        # Shared state files, a missing state, and the project filter with several sources are refused.
        for broken, env in (([sources[0], {**sources[1], "state": sources[0]["state"]}], {}),
                            ([{"id": other}], {}), ([], {}), (sources, {"NOTION_PAGE_SCOPE": "project-done"}),
                            ([sources[0], {**sources[1], "id": SOURCE.upper()}], {}),
                            ([{**sources[0], "state": f"{state}/sources"}, sources[1]], {}),
                            ([sources[1]], {"NOTION_PAGE_SCOPE": "project-done"}),
                            ([sources[0], {**sources[1], "state": f"{state}/./sync.sqlite"}], {}),
                            ([sources[0], {**sources[1], "state": f"{state}/other/infra.sqlite"}], {})):
            with self.subTest(broken=broken, env=env):
                self.assertNotEqual(run(broken, **env)[0], 0)
        # While the full job holds the shared lock, an incremental run over several sources skips.
        import fcntl
        with open(f"{state}/sources.lock", "a+b") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            code, _, sync = run(sources)
        self.assertEqual((code, sync.call_count), (0, 0))

    def test_grouping_and_record_date_properties_follow_the_source(self):
        raw = {
            "id": PAGE, "last_edited_time": TIME, "parent": {"data_source_id": SOURCE},
            "properties": {
                "제목": {"type": "title", "title": [{"plain_text": "타노스 용량"}]},
                "분류": {"type": "multi_select", "multi_select": [{"name": "모니터링"}, {"name": "스토리지"}]},
                "기록일자": {"type": "created_time", "created_time": "2026-11-18T02:00:00.000Z"},
            },
        }
        page = Notion._page(raw, "분류")
        self.assertEqual((page.project, page.recorded), ("모니터링", "2026-11-18T02:00:00.000Z"))
        client = Notion("test", SOURCE, None, SimpleNamespace, project_property="분류")
        client.request = Mock(return_value=raw)
        self.assertEqual(client.page(PAGE).project, "모니터링")
        # A source without the property groups nothing and keeps no date.
        empty = Notion._page({**raw, "properties": {"제목": raw["properties"]["제목"]}}, "분류")
        self.assertEqual((empty.project, empty.recorded), (None, None))

    def test_excerpts_record_their_place_section_and_template_guidance(self):
        from uuid import uuid4

        def block(kind, text, children=()):
            identifier = str(uuid4())
            tree[identifier] = list(children)
            return {"id": identifier, "type": kind, kind: {"rich_text": [{"plain_text": text}]},
                    "has_children": bool(children)}

        tree = {}
        guide = block("callout", "", [block("heading_3", "[작성 안내사항]"), block("paragraph", "회고는 모두가 씁니다.")])
        marked = block("callout", "[작성 안내사항] 사진을 붙여 주세요", [block("paragraph", "예시 사진 설명")])
        # An instruction callout inside an ordinary callout does not hide what follows it there.
        nested = block("callout", "", [block("callout", "", [block("heading_3", "[작성 안내사항]")]),
                                       block("paragraph", "결정: 다음 주에 배포한다")])
        root = [
            block("heading_1", "0. BRIEF"),
            block("quote", "한_문장으로_간략하게_예정내용_기입"),
            block("paragraph", "인증 서버 선정 회의"),
            block("heading_1", "4. 결정 사항 & 다음 작업"),
            block("heading_2", "#결정사항"),
            block("bulleted_list_item", "Keycloak을 쓴다"),
            block("bulleted_list_item", "[이 줄은 지우고 작성해주세요] 예시 줄"),
            guide,
            block("paragraph", "다음 주까지 테스트 영역을 만든다"),
            marked,
            nested,
            block("heading_1", "5. 의사결정 트리 사용법"),
            block("paragraph", "트리를 위에서부터 읽는다"),
        ]
        client = Notion("test", SOURCE, None, SimpleNamespace)
        client._list = lambda method, path, body: iter(root if path == f"blocks/{PAGE}/children"
                                                       else tree[path.split("/")[1]])
        chunks = client.chunks(PAGE)
        self.assertEqual([c.order for c in chunks], list(range(len(chunks))))
        by_text = {c.text: c for c in chunks}
        self.assertEqual(by_text["인증 서버 선정 회의"].section, "BRIEF")
        self.assertEqual(by_text["Keycloak을 쓴다"].heading, "4. 결정 사항 & 다음 작업 › #결정사항")
        self.assertEqual(by_text["Keycloak을 쓴다"].section, "결정 사항")
        # Template instructions stay in the page (its revision does not change) but are marked.
        guidance = {c.text for c in chunks if c.guidance}
        self.assertEqual(guidance, {"한_문장으로_간략하게_예정내용_기입", "[이 줄은 지우고 작성해주세요] 예시 줄",
                                    "[작성 안내사항]", "회고는 모두가 씁니다.",
                                    "[작성 안내사항] 사진을 붙여 주세요", "예시 사진 설명"})
        # Sections are named by the heading itself, not by a word inside another heading.
        self.assertIsNone(by_text["트리를 위에서부터 읽는다"].section)
        # A heading inside a callout does not become the heading of what follows the callout.
        self.assertEqual(by_text["다음 주까지 테스트 영역을 만든다"].heading, "4. 결정 사항 & 다음 작업 › #결정사항")
        self.assertFalse(by_text["다음 주까지 테스트 영역을 만든다"].guidance)

    def test_template_pages_are_not_records(self):
        whole_source = SimpleNamespace(source_id=SOURCE, project=None)
        for title in ("{{회의록_템플릿}}", "[최종블로깅] {{활동명}}", "{{프로젝트_로깅}}"):
            self.assertFalse(Page(PAGE, TIME, None, "Not started", False, SOURCE, title).selected(whole_source), title)
        # A real record that merely mentions a placeholder stays published.
        for title in ("0315 회의", "배포 가이드의 {{환경명}} 사용법"):
            self.assertTrue(Page(PAGE, TIME, None, "Not started", False, SOURCE, title).selected(whole_source), title)

    def test_page_scope_setting_selects_project_or_whole_source(self):
        import os
        import sys
        from unittest.mock import patch

        from aims_ingestion import __main__ as cli

        modules = {"aims_agent": Mock(), "aims_agent.qdrant_store": Mock()}

        def project(**env):
            settings = {
                "NOTION_TOKEN": "test",
                "NOTION_DATA_SOURCE_ID": SOURCE,
                "AIMS_SYNC_DB": str(self.db),
                **env,
            }
            with (
                patch.dict(os.environ, settings, clear=True),
                patch.dict(sys.modules, modules),
                patch.object(sys, "argv", ["aims_ingestion", "full"]),
                patch.object(cli, "Notion") as notion,
                patch.object(cli, "synchronize", return_value={}),
                patch("builtins.print"),
                patch("sys.stderr"),
            ):
                cli.main()
            return notion.call_args.args[2]

        self.assertEqual(project(), "AIMS(Aolda Intelligence Management System)")
        self.assertEqual(project(NOTION_PROJECT_NAME="ACC"), "ACC")
        self.assertIsNone(project(NOTION_PAGE_SCOPE="all", NOTION_PROJECT_NAME="ACC"))
        for unknown in ("ALL", ""):
            with self.assertRaises(SystemExit):
                project(NOTION_PAGE_SCOPE=unknown)

    def test_whole_source_scope_still_withdraws_archived_and_moved_pages(self):
        from dataclasses import replace

        self.notion.project = None
        self.run_job()
        for gone in (replace(doc(), archived=True), replace(doc(), source_id=NESTED)):
            self.store.withdraw.reset_mock()
            self.notion.pages.return_value = [gone]
            self.notion.page.return_value = gone
            self.run_job("full")
            self.store.withdraw.assert_called_once_with(PAGE)
            self.notion.pages.return_value = [doc()]
            self.notion.page.return_value = doc()
            self.run_job("full")

    def test_whole_source_scope_queries_without_filter_or_schema_options(self):
        client = Notion("test", SOURCE, None, SimpleNamespace)
        client.request = Mock(return_value={"results": [], "has_more": False})
        list(client.pages(None))
        self.assertNotIn("filter", client.request.call_args.args[2])
        client.request = Mock(return_value={"properties": {}})
        client.check()
        client.request.assert_called_once()
        with self.assertRaises(ValueError):
            Notion("test", SOURCE, "", SimpleNamespace)

    def test_checkpoint_of_one_scope_rejects_another_scope(self):
        self.run_job()
        self.notion.project = None
        with self.assertRaisesRegex(ValueError, "different Notion scope"):
            self.run_job()

    def test_embedding_rate_limit_waits_for_the_next_window(self):
        from urllib.error import HTTPError

        from aims_ingestion.__main__ import _wait_out_rate_limit

        def refused(code):
            error = RuntimeError("Backend returned HTTP")
            error.__cause__ = HTTPError("http://embedding", code, "", {}, None)
            return error

        pauses = []
        embed = Mock(side_effect=[refused(429), refused(429), ["vector"]])
        self.assertEqual(_wait_out_rate_limit(embed, pauses.append)(["text"]), ["vector"])
        self.assertEqual(pauses, [65, 65])
        for code, calls in ((500, 1), (429, 15)):
            embed = Mock(side_effect=refused(code))
            with self.assertRaises(RuntimeError):
                _wait_out_rate_limit(embed, pauses.append)(["text"])
            self.assertEqual(embed.call_count, calls)

    def test_child_blocks_paginate_and_do_not_cross_into_separate_pages(self):
        client = Notion("test", SOURCE, "AIMS", SimpleNamespace)
        text = "가" * 1400

        def paragraph(i, s, nested):
            return {
                "id": i,
                "type": "paragraph",
                "has_children": nested,
                "paragraph": {"rich_text": [{"plain_text": s}]},
            }

        def send(method, path, body=None):
            if PAGE in path and "start_cursor" not in path:
                return {
                    "results": [paragraph(BLOCK, text, True)],
                    "has_more": True,
                    "next_cursor": "next",
                }
            if BLOCK in path:
                return {
                    "results": [paragraph(NESTED, "하위", False)],
                    "has_more": False,
                }
            return {
                "results": [{"id": NESTED, "type": "child_page", "has_children": True}],
                "has_more": False,
            }

        client.request = send
        chunks = client.chunks(PAGE)
        self.assertEqual("".join(c.text for c in chunks if c.block_id == BLOCK), text)
        self.assertEqual(chunks[-1].text, "하위")
        self.assertEqual(chunks[1].start, len(chunks[0].text))
        self.assertEqual(
            chunks[-1].url,
            "https://www.notion.so/"
            + PAGE.replace("-", "")
            + "#"
            + NESTED.replace("-", ""),
        )


if __name__ == "__main__":
    unittest.main()
