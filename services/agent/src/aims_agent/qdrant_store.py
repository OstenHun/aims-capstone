"""Versioned Notion excerpts in a pre-provisioned Qdrant collection.

An optional keyword side collection (QDRANT_KEYWORD_COLLECTION) holds one sparse keyword vector per
excerpt under the same point id. Qdrant 1.16 cannot add a vector to an existing collection, so keywords
live beside the main collection rather than in it. The main collection stays the only record: a keyword
hit counts only after its excerpt and page manifest are read from the main collection and pass the same
revision and audience checks as a meaning hit.
"""
from dataclasses import asdict, dataclass, field, replace
import http.client
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from uuid import NAMESPACE_URL, UUID, uuid5

from . import keywords


_SCOPE = "aims.notion.member.v1"
_BATCH = 32
# Document information kept in each page manifest. Readers must accept manifests without them.
_DETAILS = ("project", "status", "recorded", "source", "doc_type")
_CATALOG_FIELDS = ["page_id", "revision", "title", "first_locator", "preview", *_DETAILS, "audience"]
# Where an excerpt sits in its page. Stored beside the text, never part of the revision or the
# embedding, so filling them in for existing excerpts only rewrites payloads.
_LAYOUT = {"order": None, "heading": "", "section": None, "guidance": False}  # field: value when absent
# Template structure that tells what kind of record a page is.
_DOC_TYPES = (("회의록", {"BRIEF", "회의 안건", "결정 사항", "작업 요약"}),
              ("최종 블로깅", {"활동회고", "활동 진행과정", "초기 기획서"}),
              ("프로젝트 로깅", {"TL;DR"}))
_PREVIEW_CHARS = 150  # The opening of the body shown on the map, so terse titles still say something.
_READ = "consistency=all"
_WRITE = "wait=true&ordering=strong"
# Candidates each ranking (meaning or keywords, per query) contributes before fusion.
_PREFETCH = 48
# Fields a keyword point carries; a stored point that differs in any of them is written again.
_KEYWORD_FIELDS = ("scope", "model", "kind", "page_id", "revision", "audience", "guidance", "place", "rule")


class StoreError(RuntimeError):
    """A backend or collection contract error; never equivalent to an empty result."""


@dataclass(frozen=True)
class Chunk:
    block_id: str
    start: int
    text: str
    url: str
    order: int | None = None  # position among the page's excerpts, to read the blocks around a match
    heading: str = ""  # the headings above the block, outermost first, joined by " › "
    section: str | None = None  # a template section such as "결정 사항", when recognised
    guidance: bool = False  # template writing instructions: kept so revisions stay put, never searched


@dataclass(frozen=True)
class Hit:
    page_id: str
    revision: str
    chunk: Chunk
    # The document title when the search read the manifest (None when it did not); a list answer shows
    # it to the model. Never part of what a hit is: checks compare page, revision and excerpt.
    title: str | None = field(default=None, compare=False)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _request(method, url, headers, data):
    body = None if data is None else json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    request = urllib.request.Request(url, data=body, method=method,
                                     headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=8) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise StoreError(f"Backend returned HTTP {exc.code}") from exc
    except (OSError, ValueError, http.client.HTTPException) as exc:
        # HTTPException covers a reply cut off mid-body (IncompleteRead), which is not an OSError.
        raise StoreError("Backend unavailable or returned invalid JSON") from exc


def _point_id(*parts):
    return str(uuid5(NAMESPACE_URL, json.dumps([_SCOPE, *parts], separators=(",", ":"))))


def _match(key, value):
    return {"key": key, "match": {"value": value}}


def _url(values, key):
    value = values.get(key, "").rstrip("/")
    parsed = urllib.parse.urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment):
        raise ValueError(f"Set {key} to the configured service URL")
    return value


@dataclass
class QdrantStore:
    collection_url: str
    qdrant_key: str
    embedding_url: str
    model: str
    dimensions: int
    embedding_key: str
    vector_name: str
    min_score: float | None
    keyword_url: str = ""  # the keyword side collection; empty when keyword search is off
    keyword_key: str = ""

    @classmethod
    def from_env(cls, environ=None):
        values = os.environ if environ is None else environ
        collection = values.get("QDRANT_COLLECTION", "").strip()
        model = values.get("AIMS_EMBEDDING_MODEL", "").strip()
        dimensions = int(values.get("AIMS_EMBEDDING_DIMENSIONS", "0"))
        if not collection or collection in {".", ".."} or not model or dimensions <= 0:
            raise ValueError("Configure QDRANT_COLLECTION, AIMS_EMBEDDING_MODEL and AIMS_EMBEDDING_DIMENSIONS")
        threshold = values.get("AIMS_QDRANT_MIN_SCORE")
        min_score = float(threshold) if threshold else None
        if min_score is not None and not -1 <= min_score <= 1:
            raise ValueError("AIMS_QDRANT_MIN_SCORE must be a cosine similarity between -1 and 1")
        base = _url(values, "QDRANT_URL") + "/collections/"
        side = values.get("QDRANT_KEYWORD_COLLECTION", "").strip()
        if side in {".", ".."} or side == collection:
            raise ValueError("QDRANT_KEYWORD_COLLECTION names its own collection beside QDRANT_COLLECTION")
        return cls(base + urllib.parse.quote(collection, safe=""),
                   values.get("QDRANT_API_KEY", ""), _url(values, "AIMS_EMBEDDING_URL"), model, dimensions,
                   values.get("AIMS_EMBEDDING_API_KEY", ""), values.get("QDRANT_VECTOR_NAME", ""), min_score,
                   base + urllib.parse.quote(side, safe="") if side else "",
                   values.get("QDRANT_KEYWORD_API_KEY", ""))

    def _qdrant(self, method, path, data=None, *, side=False):
        key, url = (self.keyword_key, self.keyword_url) if side else (self.qdrant_key, self.collection_url)
        headers = {"api-key": key} if key else {}
        reply = _request(method, url + path, headers, data)
        if not isinstance(reply, dict) or reply.get("status") != "ok" or "result" not in reply:
            raise StoreError("Qdrant did not confirm the operation")
        return reply["result"]

    def check(self):
        result = self._qdrant("GET", "")
        config = result["config"]
        vectors = config["params"]["vectors"]
        vector = vectors.get(self.vector_name, {}) if self.vector_name else vectors
        if vector.get("size") != self.dimensions or vector.get("distance") != "Cosine" or vector.get("multivector_config"):
            raise StoreError("Collection vector name, cosine distance or dimension mismatch")
        metadata = config.get("metadata") or {}
        if metadata.get("aims_embedding_model", self.model) != self.model:
            raise StoreError("Collection embedding model mismatch")
        # Older Qdrant versions have no collection metadata. A previous AIMS
        # writer's model still has to match, even when dimensions are identical.
        points = self._qdrant("POST", "/points/scroll?" + _READ, {
            "filter": {"must": [_match("scope", _SCOPE)], "must_not": [_match("model", self.model)]},
            "limit": 1, "with_payload": False, "with_vector": False,
        })
        if points["points"]:
            raise StoreError("Collection contains AIMS records from a different embedding model")
        if self.keyword_url:
            side = self._qdrant("GET", "", side=True)["config"]["params"]
            sparse = (side.get("sparse_vectors") or {}).get(keywords.VECTOR) or {}
            if sparse.get("modifier") != "idf":
                raise StoreError("The keyword collection needs the keywords sparse vector with the IDF modifier")

    def _embed(self, texts):
        headers = {"Authorization": "Bearer " + self.embedding_key} if self.embedding_key else {}
        reply = _request("POST", self.embedding_url, headers, {"model": self.model, "input": texts})
        try:
            rows = sorted(reply["data"], key=lambda item: item["index"])
            if reply["model"] != self.model or [r["index"] for r in rows] != list(range(len(texts))):
                raise ValueError
            vectors = [r["embedding"] for r in rows]
            for vector in vectors:
                if (not isinstance(vector, list) or len(vector) != self.dimensions or not any(vector)
                        or not all(type(n) in (int, float) and math.isfinite(n) for n in vector)):
                    raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise StoreError("Embedding response model, indices or vectors do not match the request") from exc
        return vectors

    def _get(self, ids, *, side=False):
        result = self._qdrant("POST", "/points?" + _READ,
                              {"ids": list(dict.fromkeys(ids)), "with_payload": True, "with_vector": False}, side=side)
        return {row["id"]: row["payload"] for row in result}

    def _upsert(self, points, *, side=False):
        self._write("PUT", "/points", {"points": points}, side=side)

    def _write(self, method, path, body, *, side=False):
        result = self._qdrant(method, path + "?" + _WRITE, body, side=side)
        if result.get("status") != "completed":
            raise StoreError("Qdrant has not applied the write")

    def _filter(self, kind, page_id=None, audience=None, page_ids=None):
        must = [_match("scope", _SCOPE), _match("model", self.model), _match("kind", kind)]
        if page_id is not None:
            must.append(_match("page_id", page_id))
        if page_ids is not None:
            must.append({"key": "page_id", "match": {"any": sorted(page_ids)}})
        if audience is not None:
            # Records without an audience match no reader.
            must.append({"key": "audience", "match": {"any": sorted(audience)}})
        return {"must": must}

    def _cleanup(self, page_id, keep=None):
        filters = self._filter("chunk", page_id)
        if keep is not None:
            filters["must_not"] = [_match("revision", keep)]
        self._write("POST", "/points/delete", {"filter": filters})
        if self.keyword_url:
            self._write("POST", "/points/delete", {"filter": filters}, side=True)

    def _sync_keywords(self, rows):
        """Write the keyword points of excerpts, each (point id, payload, text), that are missing or stale.

        A point is stale when its place, audience, writing-instruction mark or keyword rule changed: the
        place line holds the page title, which can change without a new revision."""
        written = 0
        for index in range(0, len(rows), _BATCH):
            batch = rows[index:index + _BATCH]
            stored = self._get([point_id for point_id, _, _ in batch], side=True)
            changed = [(point_id, payload, text) for point_id, payload, text in batch
                       if any(stored.get(point_id, {}).get(key) != payload.get(key) for key in _KEYWORD_FIELDS)]
            if changed:
                self._upsert([{"id": point_id, "payload": payload, "vector": {
                    keywords.VECTOR: keywords.block_vector(f"{payload['place']}\n{text}")}}
                    for point_id, payload, text in changed], side=True)
                written += len(changed)
        return written

    def _keyword_row(self, point_id, common, title, chunk):
        payload = {**common, "kind": "chunk", "guidance": chunk.guidance,
                   "place": keywords.place(title, chunk.heading), "rule": keywords.RULE}
        return point_id, payload, chunk.text

    def backfill_keywords(self) -> dict:
        """Give every published excerpt of the current revisions its keyword point, from the main
        collection alone (no Notion reads, no embeddings), then remove keyword points of no current
        revision. Safe to rerun; only missing or stale points are written. Run it under the ingestion
        locks (python -m aims_ingestion backfill-keywords takes them), never beside a publication."""
        if not self.keyword_url:
            raise ValueError("Set QDRANT_KEYWORD_COLLECTION to backfill keywords")
        pages = {row["page_id"]: row for row in self._scroll_manifests(
            self._filter("page"), ["page_id", "revision", "title", "audience"])}
        body = {"filter": self._filter("chunk"), "limit": 256, "with_payload": True, "with_vector": False}
        seen = written = 0
        while True:
            result = self._qdrant("POST", "/points/scroll?" + _READ, body)
            rows = []
            for row in result["points"]:
                payload = row["payload"]
                page = pages.get(payload.get("page_id"))
                if page is None or page.get("revision") != payload.get("revision"):
                    continue
                hit = _hit(payload)
                common = {"scope": _SCOPE, "model": self.model, "page_id": hit.page_id, "revision": hit.revision,
                          "audience": payload.get("audience", [])}
                rows.append(self._keyword_row(row["id"], common, page.get("title", ""), hit.chunk))
            seen += len(rows)
            written += self._sync_keywords(rows)
            if result["next_page_offset"] is None:
                break
            body["offset"] = result["next_page_offset"]
        return {"excerpts": seen, "written": written, "removed": self._sweep_keywords()}

    def _sweep_keywords(self):
        """Delete keyword points of no current excerpt: of another revision than the page's manifest (a failed
        keyword write left them, its cleanup did not run), of withdrawn pages, and of excerpts missing from
        the main collection (a partial restore). The backfill holds the ingestion locks, so no publication
        changes either collection while this runs."""
        live = {row["page_id"]: row.get("revision") for row in self._scroll_manifests(
            self._filter("page"), ["page_id", "revision"])}
        body = {"filter": self._filter("chunk"), "limit": 1024, "with_payload": ["page_id", "revision"],
                "with_vector": False}
        removed = 0
        while True:
            result = self._qdrant("POST", "/points/scroll?" + _READ, body, side=True)
            stray = [row["id"] for row in result["points"]
                     if live.get(row["payload"].get("page_id")) != row["payload"].get("revision")]
            current = [row["id"] for row in result["points"] if row["id"] not in stray]
            if current:
                found = {row["id"] for row in self._qdrant("POST", "/points?" + _READ, {
                    "ids": current, "with_payload": False, "with_vector": False})}
                stray += [point for point in current if point not in found]
            if stray:
                self._write("POST", "/points/delete", {"points": stray}, side=True)
                removed += len(stray)
            if result["next_page_offset"] is None:
                return removed
            body["offset"] = result["next_page_offset"]

    def publish(self, page_id: str, revision: str, chunks: list[Chunk], *, title: str = "",
                project: str | None = None, status: str | None = None, recorded: str | None = None,
                source: str | None = None, audience: list[str] | tuple[str, ...] = ()):
        """Publish one page under the ingestion lock. Revisions identify immutable content.

        Title and document information live only in the page manifest, so changing them never
        re-embeds the body.
        """
        if not page_id or not revision:
            raise ValueError("A page and immutable revision are required")
        if not chunks:
            self.withdraw(page_id)
            return
        locations = {(c.block_id, c.start) for c in chunks}
        if len(locations) != len(chunks) or any(not c.block_id or c.start < 0 or not c.text for c in chunks):
            raise ValueError("Expected distinct nonempty block excerpts")
        audience = sorted(set(audience))
        manifest = _point_id("page", page_id)
        previous = self._get([manifest]).get(manifest, {})
        active = previous.get("revision") == revision
        common = {"scope": _SCOPE, "model": self.model, "page_id": page_id, "revision": revision,
                  "audience": audience}
        stale_audience = active and previous.get("audience", []) != audience
        for index in range(0, len(chunks), _BATCH):
            batch = chunks[index:index + _BATCH]
            ids = [_point_id("chunk", page_id, revision, chunk.block_id, chunk.start) for chunk in batch]
            # Full reconciliation also repairs partial restores without re-embedding healthy excerpts.
            existing = self._get(ids) if active else {}
            # An interrupted earlier run can leave excerpts with another audience than the manifest.
            stale_audience = stale_audience or any(row.get("audience", []) != audience for row in existing.values())
            moved = [(point_id, _layout(chunk)) for point_id, chunk in zip(ids, batch, strict=True)
                     if point_id in existing and any(existing[point_id].get(key, _LAYOUT[key]) != value
                                                     for key, value in _layout(chunk).items())]
            if moved:
                # Excerpts published before their place in the page was recorded get it without embedding.
                applied = self._qdrant("POST", "/points/batch?" + _WRITE, {"operations": [
                    {"set_payload": {"payload": fields, "points": [point_id]}} for point_id, fields in moved]})
                if (not isinstance(applied, list) or len(applied) != len(moved)
                        or any(result.get("status") != "completed" for result in applied)):
                    raise StoreError("Qdrant has not applied every payload update")
            missing = [(point_id, chunk) for point_id, chunk in zip(ids, batch, strict=True) if point_id not in existing]
            if not missing:
                continue
            # A new revision keeps the vector of every excerpt whose text did not change, so an edit to
            # one block (or masking one value) embeds that excerpt alone.
            kept = {} if active else self._previous_vectors(page_id, previous.get("revision"), [c for _, c in missing])
            fresh = [chunk.text for _, chunk in missing if chunk.text not in kept]
            embedded = iter(self._embed(fresh) if fresh else [])
            vectors = [kept[chunk.text] if chunk.text in kept else next(embedded) for _, chunk in missing]
            self._upsert([{
                "id": point_id, "vector": {self.vector_name: vec} if self.vector_name else vec,
                "payload": {**common, "kind": "chunk", **asdict(chunk)},
            } for (point_id, chunk), vec in zip(missing, vectors, strict=True)])
        if stale_audience:
            # Readers filter excerpts by audience. Change it on the published excerpts in place,
            # before the manifest, so no reader keeps an excerpt the new audience excludes.
            self._write("POST", "/points/payload",
                        {"payload": {"audience": audience}, "filter": self._filter("chunk", page_id)})
        first = chunks[0]
        details = {"project": project, "status": status, "recorded": recorded, "source": source,
                   "doc_type": _doc_type(chunks)}
        metadata = {"title": title.strip()[:100], "preview": _preview(chunks, title), "first_locator": {
            "block_id": first.block_id, "start": first.start, "end": first.start + min(len(first.text), 2000)},
            # Keep full values: the map derives project identity from the whole name.
            **{key: value.strip() for key, value in details.items() if value and value.strip()}}
        changed = any(previous.get(key) != metadata.get(key) for key in {*metadata, *_DETAILS})
        if not active or changed or previous.get("audience", []) != audience:
            # Update legacy manifests or renamed pages without embedding unchanged content.
            self._upsert([{"id": manifest, "vector": {}, "payload": {**common, "kind": "page", **metadata}}])
        if self.keyword_url:
            # After everything in the main collection, so a failing keyword write never holds back a new
            # revision, title or audience there. Until it is written, a new revision is found by meaning only;
            # every keyword hit is checked against the main collection anyway. The cleanup below waits for
            # it, and the next run retries both.
            self._sync_keywords([self._keyword_row(_point_id("chunk", page_id, revision, chunk.block_id, chunk.start),
                                                   common, title.strip()[:100], chunk) for chunk in chunks])
        # Also retry cleanup when a previous run died after publishing the manifest.
        self._cleanup(page_id, revision)

    def _previous_vectors(self, page_id, revision, chunks):
        """Vectors of the published revision's excerpts at the same places, by text, when the text matches."""
        if not revision:
            return {}
        ids = {_point_id("chunk", page_id, revision, chunk.block_id, chunk.start): chunk.text for chunk in chunks}
        rows = self._qdrant("POST", "/points?" + _READ, {"ids": list(ids), "with_payload": ["text"],
                                                          "with_vector": [self.vector_name] if self.vector_name else True})
        kept = {}
        for row in rows:
            vector = row.get("vector")
            if self.vector_name:
                vector = (vector or {}).get(self.vector_name) if isinstance(vector, dict) else None
            text = (row.get("payload") or {}).get("text")
            if text is not None and text == ids.get(row.get("id")) and isinstance(vector, list)                     and len(vector) == self.dimensions:
                kept[text] = vector
        return kept

    def manifest(self, page_id: str, audience: frozenset[str]) -> dict | None:
        """The current manifest of one page for this audience, read directly rather than cached."""
        payload = self._get([_point_id("page", page_id)]).get(_point_id("page", page_id))
        if (payload is None or payload.get("scope") != _SCOPE or payload.get("kind") != "page"
                or payload.get("model") != self.model or payload.get("page_id") != page_id
                or not _visible(payload, audience)):
            return None
        return {key: payload[key] for key in _CATALOG_FIELDS if key in payload}

    def catalog(self) -> list[dict]:
        """Every published page manifest without body text, for the project map."""
        return self._scroll_manifests(self._filter("page"), _CATALOG_FIELDS)

    def published_pages(self, source: str | None = None) -> set[str]:
        filters = self._filter("page")
        if source is not None:
            # Manifests written before sources were recorded belong to the only source at the time.
            filters["should"] = [_match("source", source), {"is_empty": {"key": "source"}}]
        return {row["page_id"] for row in self._scroll_manifests(filters, ["page_id"])}

    def _scroll_manifests(self, filters, fields):
        rows = []
        body = {"filter": filters, "limit": 256, "with_payload": fields, "with_vector": False}
        while True:
            result = self._qdrant("POST", "/points/scroll?" + _READ, body)
            for row in result["points"]:
                payload = row["payload"]
                page = payload["page_id"]
                if str(UUID(page)) != page or row["id"] != _point_id("page", page):
                    raise StoreError("Invalid page manifest identity")
                rows.append(payload)
            offset = result["next_page_offset"]
            if offset is None:
                return rows
            body["offset"] = offset

    def belongs_to_other_source(self, page_id: str, source: str) -> bool:
        """True when another data source has published this page, e.g. after a move between sources."""
        payload = self._get([_point_id("page", page_id)]).get(_point_id("page", page_id)) or {}
        return payload.get("source") not in (None, source)

    def withdraw(self, page_id: str):
        self._write("POST", "/points/delete", {"points": [_point_id("page", page_id)]})
        self._cleanup(page_id)

    def search(self, question: str, *, audience: frozenset[str], page_id: str | None = None,
               page_ids: list[str] | None = None, limit: int = 3, floor: bool = True,
               rewrites: tuple[str, ...] = (), spread: bool = False) -> list[Hit]:
        """Excerpts closest to the question; page_ids limits them to a chosen project or workspace.
        floor=False skips the score floor, for a search that only ranks within a few pages.

        With the keyword collection, each query's meaning and keyword rankings are fused (RRF).
        rewrites are further queries for the same question. spread=True asks for many documents: each
        query's best documents are taken in turn, one excerpt per document; otherwise the queries'
        rankings are fused."""
        if not question.strip() or not 1 <= limit <= 64 or len(rewrites) > 3 or not all(
                isinstance(query, str) and query.strip() for query in rewrites):
            raise ValueError("Expected a question, at most three rewrites and a result limit between 1 and 64")
        if not audience or page_ids == []:
            return []
        if self.keyword_url or rewrites or spread:
            return self._fused_search((question, *rewrites), audience, page_id, page_ids, limit, floor, spread)
        vector, = self._embed([question])
        filters = self._filter("chunk", page_id, audience, page_ids)
        # Template writing instructions are never evidence.
        filters["must_not"] = [_match("guidance", True)]
        query = {"query": vector, "filter": filters, "limit": max(_BATCH, limit),
                 "with_payload": True, "offset": 0}
        if self.vector_name:
            query["using"] = self.vector_name
        if self.min_score is not None and floor:
            query["score_threshold"] = self.min_score
        hits = []
        seen = set()
        live_revisions = {}
        while len(hits) < limit:
            rows = self._qdrant("POST", "/points/query?" + _READ, query)["points"]
            if not rows:
                break
            manifest_ids = [_point_id("page", row["payload"]["page_id"]) for row in rows]
            manifests = self._get(manifest_ids)
            for row, manifest_id in zip(rows, manifest_ids, strict=True):
                payload = row["payload"]
                revision = payload["revision"]
                manifest = manifests.get(manifest_id, {})
                if (manifest.get("revision") != revision or not _visible(manifest, audience) or row["id"] in seen
                        or live_revisions.setdefault(manifest_id, revision) != revision):
                    continue
                hits.append(replace(_hit(payload), title=manifest.get("title", "")))
                seen.add(row["id"])
                if len(hits) == limit:
                    break
            if len(rows) < query["limit"]:
                break
            query["offset"] += len(rows)
        return hits

    def _fused_search(self, queries, audience, page_id, page_ids, limit, floor, spread):
        filters = self._filter("chunk", page_id, audience, page_ids)
        filters["must_not"] = [_match("guidance", True)]
        depth = max(_PREFETCH, limit)
        meaning = []
        for vector in self._embed(list(queries)):
            search = {"query": vector, "filter": filters, "limit": depth, "with_payload": True}
            if self.vector_name:
                search["using"] = self.vector_name
            if self.min_score is not None and floor:
                search["score_threshold"] = self.min_score
            meaning.append(search)
        found = self._qdrant("POST", "/points/query/batch?" + _READ, {"searches": meaning})
        payloads = {row["id"]: row["payload"] for result in found for row in result["points"]}
        rankings = [[[row["id"] for row in result["points"]]] for result in found]
        if self.keyword_url:
            asked = [(n, keywords.query_vector(query)) for n, query in enumerate(queries)]
            asked = [(n, vector) for n, vector in asked if vector["indices"]]
            if asked:
                words = self._qdrant("POST", "/points/query/batch?" + _READ, {"searches": [
                    {"query": vector, "using": keywords.VECTOR, "filter": filters, "limit": depth,
                     "with_payload": False} for _, vector in asked]}, side=True)
                for (n, _), result in zip(asked, words, strict=True):
                    rankings[n].append([row["id"] for row in result["points"]])
        per_query = [keywords.rrf(*lists) for lists in rankings]
        # Every candidate is read back from the main collection, which alone says what is published and to
        # whom, before any is chosen: an earlier revision or a stray keyword point never takes the place of
        # a current excerpt of the same document.
        candidates = list(dict.fromkeys(point for ranking in per_query for point in ranking))
        missing = [point for point in candidates if point not in payloads]
        if missing:
            payloads.update(self._get(missing))
        manifest_ids = {point: _point_id("page", payloads[point].get("page_id")) for point in candidates
                        if point in payloads}
        manifests = self._get(list(set(manifest_ids.values()))) if manifest_ids else {}

        def current(point):
            payload = payloads.get(point)
            if payload is None:
                return False
            manifest = manifests.get(manifest_ids[point], {})
            return (payload.get("scope") == _SCOPE and payload.get("kind") == "chunk" and payload.get("model") == self.model
                    and not payload.get("guidance") and _visible(payload, audience)
                    and (page_ids is None or payload.get("page_id") in page_ids)
                    and (page_id is None or payload.get("page_id") == page_id)
                    and manifest.get("revision") == payload.get("revision") and _visible(manifest, audience))

        per_query = [[point for point in ranking if current(point)] for ranking in per_query]
        if spread:
            order = _in_turn(per_query, {point: payloads[point]["page_id"] for point in candidates if current(point)})
        else:
            order = keywords.rrf(*per_query)
        return [replace(_hit(payloads[point]), title=manifests.get(manifest_ids[point], {}).get("title", ""))
                for point in order[:limit]]

    def neighbors(self, hits: list[Hit], *, audience: frozenset[str], reach: int = 1) -> dict[tuple, Hit]:
        """The searchable excerpts within reach blocks before and after each hit, from the same page
        revision, keyed by (page_id, revision, order). A heading found alone gets the text under it."""
        if not 1 <= reach <= 5:
            raise ValueError("Read between one and five blocks around a match")
        around = [{"must": [_match("page_id", hit.page_id), _match("revision", hit.revision),
                            {"key": "order", "range": {"gte": hit.chunk.order - reach, "lte": hit.chunk.order + reach}}]}
                  for hit in hits if hit.chunk.order is not None]
        if not around:
            return {}
        filters = self._filter("chunk", audience=audience)
        filters["should"] = around
        filters["must_not"] = [_match("guidance", True)]
        rows = self._qdrant("POST", "/points/scroll?" + _READ, {
            "filter": filters, "limit": (2 * reach + 1) * len(around), "with_payload": True, "with_vector": False})["points"]
        found = {}
        for row in rows:
            if row["payload"].get("model") == self.model:
                hit = _hit(row["payload"])
                found[(hit.page_id, hit.revision, hit.chunk.order)] = hit
        return found

    def resolve_all(self, hits: list[Hit], *, audience: frozenset[str]) -> bool:
        """True when every hit is still published, readable by the audience and unchanged, read in one call."""
        if not hits:
            return True
        manifest_ids = [_point_id("page", hit.page_id) for hit in hits]
        chunk_ids = [_point_id("chunk", hit.page_id, hit.revision, hit.chunk.block_id, hit.chunk.start) for hit in hits]
        points = self._get(manifest_ids + chunk_ids)
        for hit, manifest_id, chunk_id in zip(hits, manifest_ids, chunk_ids, strict=True):
            manifest, chunk = points.get(manifest_id, {}), points.get(chunk_id)
            if (manifest.get("revision") != hit.revision or not _visible(manifest, audience) or chunk is None
                    or not _visible(chunk, audience) or chunk.get("model") != self.model or _hit(chunk) != hit
                    # A title the model read must still be the document's title.
                    or (hit.title is not None and manifest.get("title", "") != hit.title)):
                return False
        return True

    # Project summary nodes (kind "project_node") sit beside the pages they summarise, without a vector.
    # Ingestion never touches them: its cleanup and reads all filter on kind "page" or "chunk".

    def project_nodes(self, project: str, audience: frozenset[str] | None = None) -> list[dict]:
        """The stored summary nodes of one project, for the given audience (every node when None)."""
        filters = self._filter("project_node", audience=audience)
        filters["must"].append(_match("project", project))
        rows, body = [], {"filter": filters, "limit": 64, "with_payload": True, "with_vector": False}
        while True:
            result = self._qdrant("POST", "/points/scroll?" + _READ, body)
            rows.extend(row["payload"] for row in result["points"]
                        if row["id"] == _point_id("project_node", row["payload"].get("project"),
                                                  row["payload"].get("facet"), row["payload"].get("group")))
            if result["next_page_offset"] is None:
                return rows
            body["offset"] = result["next_page_offset"]

    def put_project_node(self, node: dict):
        """Write one summary node; the identity is its project, facet and audience group."""
        if set(node) & {"scope", "model", "kind"} or not node.get("project") or not node.get("facet"):
            raise ValueError("A node names its project and facet, and nothing the store sets itself")
        group = node.get("group")
        if node.get("audience") != [group]:
            raise ValueError("A node is written for exactly one audience group")
        self._upsert([{"id": _point_id("project_node", node["project"], node["facet"], group), "vector": {},
                       "payload": {"scope": _SCOPE, "model": self.model, "kind": "project_node", **node}}])

    def resolve(self, hit: Hit, *, audience: frozenset[str]) -> Hit | None:
        manifest_id = _point_id("page", hit.page_id)
        chunk_id = _point_id("chunk", hit.page_id, hit.revision, hit.chunk.block_id, hit.chunk.start)
        points = self._get([manifest_id, chunk_id])
        manifest = points.get(manifest_id, {})
        if (manifest.get("revision") == hit.revision and _visible(manifest, audience) and chunk_id in points
                and _visible(points[chunk_id], audience)
                and points[chunk_id].get("model") == self.model and _hit(points[chunk_id]) == hit):
            return hit
        return None


@dataclass
class ReportStore:
    """Reader reports that a project node is wrong, in their own small collection.

    The question server holds a key that may write only this collection, so a reader action can never
    change published documents or nodes. A report is identified by the node version it is about, so
    reporting the same version again changes nothing.
    """
    collection_url: str
    qdrant_key: str

    @classmethod
    def from_env(cls, environ=None, key_name="AIMS_REPORTS_QDRANT_API_KEY"):
        """None when no report collection is configured."""
        values = os.environ if environ is None else environ
        collection = values.get("AIMS_REPORTS_COLLECTION", "").strip()
        if not collection:
            return None
        key = values.get(key_name, "").strip()
        # Its own collection and its own key: a reader action must never reach the documents.
        if collection in {".", "..", values.get("QDRANT_COLLECTION", "").strip()} or not key:
            raise ValueError(f"Set AIMS_REPORTS_COLLECTION to the report collection and {key_name} to its own key")
        return cls(_url(values, "QDRANT_URL") + "/collections/" + urllib.parse.quote(collection, safe=""), key)

    def _qdrant(self, method, path, data=None):
        headers = {"api-key": self.qdrant_key} if self.qdrant_key else {}
        reply = _request(method, self.collection_url + path, headers, data)
        if not isinstance(reply, dict) or reply.get("status") != "ok" or "result" not in reply:
            raise StoreError("Qdrant did not confirm the operation")
        return reply["result"]

    def add(self, *, project: str, facet: str, group: str, version: str, reported_at: str):
        report = {"scope": _SCOPE, "kind": "node_report", "project": project, "facet": facet, "group": group,
                  "version": version, "reported_at": reported_at}
        point = _point_id("node_report", project, facet, group, version)
        # Two readers reporting the same version at once may both write; the record stays one point.
        if self._qdrant("POST", "/points?" + _READ, {"ids": [point], "with_payload": False, "with_vector": False}):
            return  # this version was reported already; nothing to write
        result = self._qdrant("PUT", "/points?" + _WRITE, {"points": [{"id": point, "vector": {}, "payload": report}]})
        if result.get("status") != "completed":
            raise StoreError("Qdrant has not applied the write")

    def reported(self, project: str | None = None) -> set[tuple[str, str, str, str]]:
        """(project, facet, group, node version) of every report, optionally of one project."""
        must = [_match("scope", _SCOPE), _match("kind", "node_report")]
        if project is not None:
            must.append(_match("project", project))
        body = {"filter": {"must": must}, "limit": 256, "with_payload": True, "with_vector": False}
        found = set()
        while True:
            result = self._qdrant("POST", "/points/scroll?" + _READ, body)
            for row in result["points"]:
                payload = row["payload"]
                key = tuple(payload.get(field) for field in ("project", "facet", "group", "version"))
                if all(isinstance(value, str) for value in key) and row["id"] == _point_id("node_report", *key):
                    found.add(key)
            if result["next_page_offset"] is None:
                return found
            body["offset"] = result["next_page_offset"]


def _preview(chunks, title):
    """The first words of the body, skipping a block that only repeats the title."""
    words = []
    for chunk in chunks:
        text = " ".join(chunk.text.split())
        if text and text != " ".join(title.split()):
            words.append(text)
        if sum(len(word) + 1 for word in words) > _PREVIEW_CHARS:
            break
    preview = " ".join(words)
    return preview if len(preview) <= _PREVIEW_CHARS else preview[:_PREVIEW_CHARS - 1].rstrip() + "…"


def _visible(payload, audience):
    """A reader sees a record when they belong to at least one of its audience groups."""
    return not audience.isdisjoint(payload.get("audience") or ())


def _in_turn(rankings, pages):
    """One excerpt per document, taking each query's best remaining document in turn.

    Fusing several queries into one score lets the documents every query half-matches (for "스토리지
    이슈", general plans that mention storage) crowd out the ones a single rewrite finds well (Ceph
    recovery notes). Taking turns gives every query its best documents (measured 11-24: storage documents
    among the first ten, 2 with fusion, 4 in turn)."""
    order, taken, cursors = [], set(), [0] * len(rankings)
    while any(cursor < len(ranking) for cursor, ranking in zip(cursors, rankings, strict=True)):
        for n, ranking in enumerate(rankings):
            while cursors[n] < len(ranking):
                point = ranking[cursors[n]]
                cursors[n] += 1
                page = pages.get(point)
                if page is not None and page not in taken:
                    taken.add(page)
                    order.append(point)
                    break
    return order


def _hit(payload):
    return Hit(payload["page_id"], payload["revision"],
               Chunk(payload["block_id"], payload["start"], payload["text"], payload["url"],
                     payload.get("order"), payload.get("heading", ""), payload.get("section"),
                     payload.get("guidance", False)))


def _layout(chunk):
    return {key: getattr(chunk, key, default) for key, default in _LAYOUT.items()}


def _doc_type(chunks):
    """The record type a page's template sections show, or None for a free-form page."""
    sections = {getattr(chunk, "section", None) for chunk in chunks}
    return next((name for name, marks in _DOC_TYPES if sections & marks), None)
