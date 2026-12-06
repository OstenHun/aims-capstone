import os
import unittest
from dataclasses import replace
from unittest.mock import patch

from aims_agent.qdrant_store import Chunk, Hit, QdrantStore, StoreError


PAGE = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaa003"
BLOCK = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbb002"
SOURCE = Chunk(BLOCK, 12, "기존 원문", f"https://www.notion.so/{PAGE.replace('-', '')}#{BLOCK.replace('-', '')}")
MEMBERS = frozenset({"aolda-members"})
ENV = {"QDRANT_URL": "http://qdrant:6333", "QDRANT_COLLECTION": "aims",
       "AIMS_EMBEDDING_URL": "http://models/v1/embeddings", "AIMS_EMBEDDING_MODEL": "test-encoder",
       "AIMS_EMBEDDING_DIMENSIONS": "2"}


class StoreTests(unittest.TestCase):
    def setUp(self):
        with patch.dict(os.environ, ENV, clear=True):
            self.store = QdrantStore.from_env()

    def test_missing_embedding_destination_is_an_error(self):
        with patch.dict(os.environ, {"QDRANT_URL": "http://qdrant"}, clear=True), self.assertRaises(ValueError):
            QdrantStore.from_env()

        with patch.dict(os.environ, {"QDRANT_URL": "http://unrelated"}, clear=True):
            store = QdrantStore.from_env(ENV)
        self.assertEqual(store.collection_url, "http://qdrant:6333/collections/aims")

    def test_existing_vector_configuration_must_match(self):
        for vectors in [{"size": 3, "distance": "Cosine"}, {"size": 2, "distance": "Dot"},
                        {"other": {"size": 2, "distance": "Cosine"}}]:
            with self.subTest(vectors=vectors), patch.object(self.store, "_qdrant", return_value={
                "config": {"params": {"vectors": vectors}}}), self.assertRaises(StoreError):
                self.store.check()

    def test_embeddings_reorder_indices_and_reject_wrong_model_or_dimension(self):
        response = {"model": "test-encoder", "data": [
            {"index": 1, "embedding": [0, 1]}, {"index": 0, "embedding": [1, 0]}]}
        with patch("aims_agent.qdrant_store._request", return_value=response):
            self.assertEqual(self.store._embed(["a", "b"]), [[1, 0], [0, 1]])
        for malformed in [dict(response, model="different"), dict(response, data=[]),
                          dict(response, data=[{"index": 0, "embedding": [1]}]),
                          dict(response, data=[{"index": 0, "embedding": [float("nan"), 1]}])]:
            with patch("aims_agent.qdrant_store._request", return_value=malformed), self.assertRaises(StoreError):
                self.store._embed(["a"])

    def test_stage_failure_never_switches_manifest(self):
        with patch.object(self.store, "_get", return_value={}), \
             patch.object(self.store, "_embed", side_effect=StoreError("unavailable")), \
             patch.object(self.store, "_upsert") as writes, self.assertRaises(StoreError):
            self.store.publish(PAGE, "r1", [SOURCE])
        writes.assert_not_called()

    def test_duplicate_locations_rejected_before_publication(self):
        with self.assertRaises(ValueError):
            self.store.publish(PAGE, "r1", [SOURCE, replace(SOURCE, text="다른 내용")])

    def test_published_pages_follows_scroll_cursor(self):
        from aims_agent.qdrant_store import _point_id
        replies = [{"points": [{"id": _point_id("page", PAGE), "payload": {"page_id": PAGE}}], "next_page_offset": "token"},
                   {"points": [], "next_page_offset": None}]
        with patch.object(self.store, "_qdrant", side_effect=replies) as request:
            self.assertEqual(self.store.published_pages(), {PAGE})
        self.assertEqual(request.call_args.args[2]["offset"], "token")
        self.assertNotIn("should", request.call_args.args[2]["filter"])

    def test_reconciliation_reads_only_its_own_or_unlabelled_source(self):
        with patch.object(self.store, "_qdrant", return_value={"points": [], "next_page_offset": None}) as request:
            self.store.published_pages(source="dddddddd-dddd-4ddd-8ddd-ddddddddd001")
        self.assertEqual(request.call_args.args[2]["filter"]["should"], [
            {"key": "source", "match": {"value": "dddddddd-dddd-4ddd-8ddd-ddddddddd001"}},
            {"is_empty": {"key": "source"}}])

    def test_catalog_rejects_a_manifest_with_a_forged_identity(self):
        reply = {"points": [{"id": "forged", "payload": {"page_id": PAGE}}], "next_page_offset": None}
        with patch.object(self.store, "_qdrant", return_value=reply), self.assertRaises(StoreError):
            self.store.catalog()

    def test_document_details_update_only_the_manifest(self):
        from aims_agent.qdrant_store import _point_id

        manifest_id = _point_id("page", PAGE)
        stored = {manifest_id: {"revision": "r1", "title": "문서 제목", "first_locator": {
                      "block_id": BLOCK, "start": SOURCE.start, "end": SOURCE.start + len(SOURCE.text)}},
                  _point_id("chunk", PAGE, "r1", BLOCK, SOURCE.start): {"text": SOURCE.text}}
        details = {"project": "ACC", "status": "In progress", "recorded": "2026-11-01",
                   "source": "dddddddd-dddd-4ddd-8ddd-ddddddddd001"}
        with patch.object(self.store, "_get", side_effect=lambda ids: {i: stored[i] for i in ids if i in stored}),              patch.object(self.store, "_upsert") as writes, patch.object(self.store, "_cleanup"),              patch.object(self.store, "_embed") as embed:
            self.store.publish(PAGE, "r1", [SOURCE], title="문서 제목", **details)
            embed.assert_not_called()
            manifest = writes.call_args.args[0][0]["payload"]
            self.assertEqual({key: manifest[key] for key in details}, details)
            stored[manifest_id] = manifest
            writes.reset_mock()
            self.store.publish(PAGE, "r1", [SOURCE], title="문서 제목", **details)
            writes.assert_not_called()
            # Clearing a property also rewrites the manifest without the stale value.
            self.store.publish(PAGE, "r1", [SOURCE], title="문서 제목", **dict(details, status=None))
            self.assertNotIn("status", writes.call_args.args[0][0]["payload"])
        embed.assert_not_called()

    def test_page_owned_by_another_source(self):
        from aims_agent.qdrant_store import _point_id
        for stored, expected in (({}, False), ({"source": "a"}, False), ({"source": "b"}, True), ({"revision": "r"}, False)):
            with patch.object(self.store, "_get", return_value={_point_id("page", PAGE): stored} if stored else {}):
                self.assertEqual(self.store.belongs_to_other_source(PAGE, "a"), expected)

    def test_manifest_read_ignores_other_models_and_chunks(self):
        from aims_agent.qdrant_store import _point_id
        payload = {"scope": "aims.notion.member.v1", "model": "test-encoder", "kind": "page", "page_id": PAGE,
                   "revision": "r1", "title": "제목", "project": "ACC", "audience": ["aolda-members"]}
        with patch.object(self.store, "_get", return_value={_point_id("page", PAGE): payload}):
            self.assertEqual(self.store.manifest(PAGE, MEMBERS), {"page_id": PAGE, "revision": "r1", "title": "제목",
                                                                  "project": "ACC", "audience": ["aolda-members"]})
            self.assertIsNone(self.store.manifest(PAGE, frozenset({"aolda-leads"})))
        with patch.object(self.store, "_get", return_value={_point_id("page", PAGE): dict(payload, model="other")}):
            self.assertIsNone(self.store.manifest(PAGE, MEMBERS))

    def test_missing_chunks_of_a_published_revision_are_repaired(self):
        with patch.object(self.store, "_get", side_effect=lambda ids: (
                {ids[0]: {"revision": "r1"}} if len(ids) == 1 and ids[0] == manifest_id else {})), \
             patch.object(self.store, "_upsert") as writes, patch.object(self.store, "_cleanup"), \
             patch.object(self.store, "_embed", return_value=[[1, 0]]):
            from aims_agent.qdrant_store import _point_id
            manifest_id = _point_id("page", PAGE)
            self.store.publish(PAGE, "r1", [SOURCE])
        self.assertEqual(writes.call_args_list[0].args[0][0]["payload"]["text"], SOURCE.text)

    def test_new_revision_embeds_only_excerpts_whose_text_changed(self):
        from aims_agent.qdrant_store import _point_id

        other = replace(SOURCE, block_id="0f0f0f0f-0000-4000-8000-000000000000", start=0, text="바뀐 원문")
        old_same = _point_id("chunk", PAGE, "r1", SOURCE.block_id, SOURCE.start)
        old_changed = _point_id("chunk", PAGE, "r1", other.block_id, other.start)
        previous = [{"id": old_same, "payload": {"text": SOURCE.text}, "vector": [0.5, 0.5]},
                    {"id": old_changed, "payload": {"text": "가리기 전 원문"}, "vector": [0.9, 0.1]}]
        with patch.object(self.store, "_get", side_effect=lambda ids: (
                {ids[0]: {"revision": "r1"}} if ids == [_point_id("page", PAGE)] else {})), \
             patch.object(self.store, "_qdrant", return_value=previous) as read, \
             patch.object(self.store, "_upsert") as writes, patch.object(self.store, "_cleanup"), \
             patch.object(self.store, "_embed", return_value=[[0, 1]]) as embed:
            self.store.publish(PAGE, "r2", [SOURCE, other])
        embed.assert_called_once_with(["바뀐 원문"])
        self.assertEqual(set(read.call_args.args[2]["ids"]), {old_same, old_changed})
        chunks = {point["payload"]["text"]: point["vector"] for point in writes.call_args_list[0].args[0]}
        self.assertEqual(chunks, {SOURCE.text: [0.5, 0.5], "바뀐 원문": [0, 1]})

    def test_full_publish_backfills_manifest_without_reembedding_unchanged_chunks(self):
        from aims_agent.qdrant_store import _point_id

        initial = {_point_id("page", PAGE): {"revision": "r1"},
                   _point_id("chunk", PAGE, "r1", BLOCK, SOURCE.start): {"text": SOURCE.text}}
        with patch.object(self.store, "_get", side_effect=lambda ids: {i: initial[i] for i in ids}), \
             patch.object(self.store, "_upsert") as writes, patch.object(self.store, "_cleanup"), \
             patch.object(self.store, "_embed") as embed:
            self.store.publish(PAGE, "r1", [SOURCE], title="문서 제목")
        embed.assert_not_called()
        writes.assert_called_once()
        manifest = writes.call_args.args[0][0]["payload"]
        self.assertEqual(manifest["title"], "문서 제목")
        self.assertEqual(manifest["first_locator"], {"block_id": BLOCK, "start": SOURCE.start,
                         "end": SOURCE.start + len(SOURCE.text)})

    def test_place_in_the_page_fills_existing_excerpts_without_embedding(self):
        from aims_agent.qdrant_store import _point_id

        placed = replace(SOURCE, order=3, heading="4. 결정 사항 & 다음 작업", section="결정 사항")
        chunk_id = _point_id("chunk", PAGE, "r1", BLOCK, SOURCE.start)
        stored = {_point_id("page", PAGE): {"revision": "r1"}, chunk_id: {"text": SOURCE.text}}
        applied = [{"operation_id": 1, "status": "completed"}]
        with patch.object(self.store, "_get", side_effect=lambda ids: {i: stored[i] for i in ids if i in stored}), \
             patch.object(self.store, "_upsert") as upserts, patch.object(self.store, "_qdrant", return_value=applied) as writes, \
             patch.object(self.store, "_cleanup"), patch.object(self.store, "_embed") as embed:
            self.store.publish(PAGE, "r1", [placed], title="회의")
            embed.assert_not_called()
            (method, path, body), = (call.args for call in writes.call_args_list)
            self.assertEqual((method, path.split("?")[0]), ("POST", "/points/batch"))
            self.assertEqual(body["operations"], [{"set_payload": {"points": [chunk_id], "payload": {
                "order": 3, "heading": "4. 결정 사항 & 다음 작업", "section": "결정 사항", "guidance": False}}}])
            # An operation Qdrant did not complete fails the page instead of passing silently.
            writes.return_value = [{"operation_id": 1, "status": "acknowledged"}]
            with self.assertRaises(StoreError):
                self.store.publish(PAGE, "r1", [placed], title="회의")
            writes.return_value = applied
            # The manifest learns what kind of record the page is.
            self.assertEqual(upserts.call_args.args[0][0]["payload"]["doc_type"], "회의록")
            # Already placed excerpts are left alone.
            stored[chunk_id] = {"text": SOURCE.text, "order": 3, "heading": "4. 결정 사항 & 다음 작업",
                                "section": "결정 사항", "guidance": False}
            writes.reset_mock()
            self.store.publish(PAGE, "r1", [placed], title="회의")
            writes.assert_not_called()

    def test_search_leaves_out_template_guidance_and_keeps_to_the_chosen_pages(self):
        queries = []

        def qdrant(method, path, body=None):
            queries.append(body)
            return {"points": []}

        with patch.object(self.store, "_embed", return_value=[[1, 0]]), patch.object(self.store, "_qdrant", side_effect=qdrant):
            self.store.search("결정", audience=MEMBERS, page_ids=[PAGE])
            self.assertEqual(self.store.search("결정", audience=MEMBERS, page_ids=[]), [])
        body, = queries
        self.assertIn({"key": "guidance", "match": {"value": True}}, body["filter"]["must_not"])
        self.assertIn({"key": "page_id", "match": {"any": [PAGE]}}, body["filter"]["must"])

    def test_neighbours_come_from_the_same_revision_and_resolve_all_checks_every_block(self):
        from dataclasses import asdict
        from aims_agent.qdrant_store import _point_id

        hit = Hit(PAGE, "r1", replace(SOURCE, order=3))
        after = replace(SOURCE, start=0, text="아래 본문", order=4)
        rows = {"points": [{"id": "x", "payload": {"model": "test-encoder", "page_id": PAGE, "revision": "r1",
                                                   **asdict(after)}}]}
        with patch.object(self.store, "_qdrant", return_value=rows) as qdrant:
            around = self.store.neighbors([hit], audience=MEMBERS)
        body = qdrant.call_args.args[2]
        self.assertEqual(body["filter"]["should"][0]["must"][2], {"key": "order", "range": {"gte": 2, "lte": 4}})
        self.assertEqual(around, {(PAGE, "r1", 4): Hit(PAGE, "r1", after)})
        chunk = {"model": "test-encoder", "page_id": PAGE, "revision": "r1", "audience": ["aolda-members"],
                 **asdict(hit.chunk)}
        points = {_point_id("page", PAGE): {"revision": "r1", "audience": ["aolda-members"]},
                  _point_id("chunk", PAGE, "r1", BLOCK, SOURCE.start): chunk}
        with patch.object(self.store, "_get", return_value=points) as get:
            self.assertTrue(self.store.resolve_all([hit], audience=MEMBERS))
            self.assertFalse(self.store.resolve_all([hit, Hit(PAGE, "r1", after)], audience=MEMBERS))
            self.assertFalse(self.store.resolve_all([hit], audience=frozenset({"aolda-leads"})))
        self.assertEqual(get.call_count, 3)

    def test_search_skips_a_full_batch_of_unpublished_or_obsolete_results(self):
        from dataclasses import asdict
        from aims_agent.qdrant_store import _point_id
        old = {"page_id": PAGE, "revision": "old", "audience": ["aolda-members"], **asdict(SOURCE)}
        live = dict(old, revision="r1")
        rows = [{"points": [{"id": str(i), "payload": old} for i in range(32)]},
                {"points": [{"id": "live", "payload": live}]}]
        with patch.object(self.store, "_embed", return_value=[[1, 0]]), \
             patch.object(self.store, "_qdrant", side_effect=rows), \
             patch.object(self.store, "_get", return_value={_point_id("page", PAGE): {
                 "revision": "r1", "audience": ["aolda-members"]}}):
            self.assertEqual(self.store.search("원문", audience=MEMBERS, page_id=PAGE), [Hit(PAGE, "r1", SOURCE)])

    def test_resolve_rejects_fabricated_excerpt(self):
        hit = Hit(PAGE, "r1", SOURCE)
        with patch.object(self.store, "_get", return_value={}):
            self.assertIsNone(self.store.resolve(hit, audience=MEMBERS))

    def test_resolve_and_search_keep_to_the_reader_audience(self):
        from dataclasses import asdict
        from aims_agent.qdrant_store import _point_id
        hit = Hit(PAGE, "r1", SOURCE)
        chunk = {"model": "test-encoder", "page_id": PAGE, "revision": "r1", "audience": ["aolda-leads"], **asdict(SOURCE)}
        points = {_point_id("page", PAGE): {"revision": "r1", "audience": ["aolda-leads"]},
                  _point_id("chunk", PAGE, "r1", BLOCK, SOURCE.start): chunk}
        with patch.object(self.store, "_get", return_value=points):
            self.assertIsNone(self.store.resolve(hit, audience=MEMBERS))
            self.assertEqual(self.store.resolve(hit, audience=frozenset({"aolda-leads", "x"})), hit)
        with patch.object(self.store, "_embed", return_value=[[1, 0]]),              patch.object(self.store, "_qdrant", return_value={"points": []}) as query:
            self.store.search("원문", audience=MEMBERS)
        self.assertIn({"key": "audience", "match": {"any": ["aolda-members"]}}, query.call_args.args[2]["filter"]["must"])
        with patch.object(self.store, "_embed") as embed:
            self.assertEqual(self.store.search("원문", audience=frozenset()), [])
        embed.assert_not_called()

    def test_audience_change_rewrites_payloads_without_embedding(self):
        from aims_agent.qdrant_store import _point_id
        manifest_id = _point_id("page", PAGE)
        stored = {manifest_id: {"revision": "r1", "title": "제목", "preview": "기존 원문", "audience": ["aolda-members"], "first_locator": {
                      "block_id": BLOCK, "start": SOURCE.start, "end": SOURCE.start + len(SOURCE.text)}},
                  _point_id("chunk", PAGE, "r1", BLOCK, SOURCE.start): {"text": SOURCE.text, "audience": ["aolda-members"]}}
        with patch.object(self.store, "_get", side_effect=lambda ids: {i: stored[i] for i in ids if i in stored}),              patch.object(self.store, "_upsert") as writes, patch.object(self.store, "_cleanup"),              patch.object(self.store, "_write") as payloads, patch.object(self.store, "_embed") as embed:
            self.store.publish(PAGE, "r1", [SOURCE], title="제목", audience=["aolda-members"])
            payloads.assert_not_called()
            writes.assert_not_called()
            self.store.publish(PAGE, "r1", [SOURCE], title="제목", audience=["aolda-leads"])
        embed.assert_not_called()
        method, path, body = payloads.call_args.args
        self.assertEqual((method, path, body["payload"]), ("POST", "/points/payload", {"audience": ["aolda-leads"]}))
        self.assertIn({"key": "page_id", "match": {"value": PAGE}}, body["filter"]["must"])
        self.assertEqual(writes.call_args.args[0][0]["payload"]["audience"], ["aolda-leads"])

    def test_manifest_keeps_the_opening_of_the_body_as_a_preview(self):
        from aims_agent.qdrant_store import _preview
        chunks = [replace(SOURCE, text="0315 회의"), replace(SOURCE, start=1, text="  배포 일정과\n담당을 정했다. "),
                  replace(SOURCE, start=2, text="가" * 300)]
        preview = _preview(chunks, "0315 회의")
        self.assertTrue(preview.startswith("배포 일정과 담당을 정했다. 가가"))
        self.assertEqual(len(preview), 150)
        self.assertTrue(preview.endswith("…"))
        self.assertEqual(_preview([replace(SOURCE, text="짧은 본문")], "제목"), "짧은 본문")

    def test_excerpts_left_with_another_audience_are_repaired(self):
        # A run changed excerpts to aolda-leads and failed; the setting went back to aolda-members.
        from aims_agent.qdrant_store import _point_id
        manifest_id = _point_id("page", PAGE)
        stored = {manifest_id: {"revision": "r1", "title": "제목", "preview": "기존 원문", "audience": ["aolda-members"], "first_locator": {
                      "block_id": BLOCK, "start": SOURCE.start, "end": SOURCE.start + len(SOURCE.text)}},
                  _point_id("chunk", PAGE, "r1", BLOCK, SOURCE.start): {"text": SOURCE.text, "audience": ["aolda-leads"]}}
        with patch.object(self.store, "_get", side_effect=lambda ids: {i: stored[i] for i in ids if i in stored}), \
             patch.object(self.store, "_upsert") as writes, patch.object(self.store, "_cleanup"), \
             patch.object(self.store, "_write") as payloads, patch.object(self.store, "_embed") as embed:
            self.store.publish(PAGE, "r1", [SOURCE], title="제목", audience=["aolda-members"])
        embed.assert_not_called()
        writes.assert_not_called()
        self.assertEqual(payloads.call_args.args[2]["payload"], {"audience": ["aolda-members"]})


if __name__ == "__main__":
    unittest.main()


def test_a_reply_cut_off_mid_body_is_a_store_error(monkeypatch):
    import http.client

    import pytest

    from aims_agent import qdrant_store

    class Cut:
        def open(self, request, timeout):
            raise http.client.IncompleteRead(b"{")
    monkeypatch.setattr(qdrant_store.urllib.request, "build_opener", lambda *handlers: Cut())
    with pytest.raises(qdrant_store.StoreError):
        qdrant_store._request("GET", "https://qdrant.example/collections/x", {}, None)
