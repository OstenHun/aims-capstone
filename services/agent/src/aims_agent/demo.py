"""Demo mode: made-up club records held in memory, run through the product's own map, search, cited
answers and project facets.

Nothing here reads Qdrant, Notion or the embedding service. DemoStore offers the read methods the member
server uses (and the two the facet builder writes with), ranks excerpts with the keyword collection's
bigram scores instead of meaning vectors, and never changes after it is loaded. The six facets of each
development project are written at start-up by the product's Builder with a scripted writer in place of
the model: the script's sentences go through the same quote checks, so only checked sentences reach the map.

Every visitor is one demo member of "aolda-members". Use it only with the demo files: they hold no real
records, so the server may listen outside loopback without a gateway.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from secrets import token_urlsafe
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import Request

from . import keywords
from .knowledge import AuthContext
from .member_answers import comparable
from .member_graph import CONTEXT_QUESTION, Organization
from .member_retrieval import MEMBER_POLICY, is_vague
from .project_facets import FACETS
from .project_nodes import Builder
from .qdrant_store import Chunk, Hit, _doc_type, _in_turn, _preview, _visible

DEMO_DIR = Path(__file__).parent / "fixtures" / "demo"
DEMO_MEMBER = "demo-member"
DEMO_REVISION = "demo-1"
# With the floor on, an excerpt must hold at least this share of the question's word pieces, each weighed
# by its rarity. Meaning search has a score floor for the same reason: a question about nothing in the
# records finds nothing. Measured on 12-07: at 0.15 the sample questions find their records (the Ceph
# question three excerpts, one at 0.2) and "동아리 회비는 얼마야?" finds nothing.
_FLOOR = 0.15


def demo_id(*parts: str) -> str:
    """A stable UUID for a demo page or block, the same on every start."""
    return str(uuid5(NAMESPACE_URL, "aims-demo/" + "/".join(parts)))


class DemoStore:
    """The QdrantStore methods the member server and the facet builder use, over fixed demo records."""

    backend = "demo"  # what /healthz reports as the retrieval backend

    def __init__(self, data: dict):
        audience = list(data["audience"])
        sources = data["sources"]
        self._pages: dict[str, dict] = {}
        self._chunks: dict[str, list[Hit]] = {}
        self._vectors: dict[tuple[str, int], dict[int, float]] = {}
        self._nodes: dict[tuple, dict] = {}
        for doc in data["documents"]:
            page = demo_id("page", doc["key"])
            chunks = []
            for order, block in enumerate(doc["blocks"]):
                block_id = demo_id("block", doc["key"], str(order))
                chunk = Chunk(block_id, 0, block["text"], f"https://www.notion.so/{UUID(page).hex}#{UUID(block_id).hex}",
                              order, block.get("heading") or "", block.get("section"), bool(block.get("guidance")))
                chunks.append(Hit(page, DEMO_REVISION, chunk))
                where = f"{doc.get('project') or ''} {doc['title']}"  # the board group names the subject too
                vector = keywords.block_vector(f"{keywords.place(where, chunk.heading)}\n{chunk.text}")
                self._vectors[(page, order)] = dict(zip(vector["indices"], vector["values"], strict=True))
            first = next(hit.chunk for hit in chunks if not hit.chunk.guidance)
            manifest = {"page_id": page, "revision": DEMO_REVISION, "title": doc["title"],
                        "first_locator": {"block_id": first.block_id, "start": 0, "end": len(first.text)},
                        "preview": _preview([hit.chunk for hit in chunks if not hit.chunk.guidance], doc["title"]),
                        "project": doc.get("project"), "status": doc.get("status"), "recorded": doc.get("recorded"),
                        "source": sources[doc["source"]], "doc_type": _doc_type([hit.chunk for hit in chunks]),
                        "audience": audience}
            self._pages[page] = {key: value for key, value in manifest.items() if value is not None}
            self._chunks[page] = chunks
        # Without meaning search, the words every block of a project shares (its title) would decide the
        # order. Rarer pieces count for more, the way inverse document frequency weighs them in BM25.
        counts: dict[int, int] = {}
        for weights in self._vectors.values():
            for index in weights:
                counts[index] = counts.get(index, 0) + 1
        total = len(self._vectors)
        self._rarity = {index: math.log(1 + (total - seen + 0.5) / (seen + 0.5)) for index, seen in counts.items()}
        self._unseen = math.log(1 + (total + 0.5) / 0.5)

    @classmethod
    def load(cls, path: Path | None = None) -> "DemoStore":
        return cls(json.loads(((path or DEMO_DIR) / "documents.json").read_text(encoding="utf-8")))

    def check(self):
        """Nothing to connect to; present so the server starts the same way as with Qdrant."""

    def catalog(self) -> list[dict]:
        return [dict(page) for page in self._pages.values()]

    def manifest(self, page_id: str, audience: frozenset[str]) -> dict | None:
        page = self._pages.get(page_id)
        return dict(page) if page is not None and _visible(page, audience) else None

    def _titled(self, hit: Hit) -> Hit:
        return replace(hit, title=self._pages[hit.page_id]["title"])

    def _ranking(self, query: str, candidates: list[Hit], floor: bool) -> list[Hit]:
        asked = keywords.query_vector(query)["indices"]
        if not asked:
            return []
        rarity = {index: self._rarity.get(index, self._unseen) for index in asked}
        whole = sum(rarity.values())
        scored = []
        for hit in candidates:
            weights = self._vectors[(hit.page_id, hit.chunk.order)]
            matched = [index for index in asked if index in weights]
            if not matched or (floor and sum(rarity[index] for index in matched) / whole < _FLOOR):
                continue
            scored.append((sum(rarity[index] * weights[index] for index in matched), hit))
        scored.sort(key=lambda pair: -pair[0])  # stable: ties keep the records' order
        return [hit for _, hit in scored]

    def search(self, question: str, *, audience: frozenset[str], page_id: str | None = None,
               page_ids: list[str] | None = None, limit: int = 3, floor: bool = True,
               rewrites: tuple[str, ...] = (), spread: bool = False) -> list[Hit]:
        """The excerpts that share the most word pieces with the question (and each rewrite)."""
        if not question.strip() or not 1 <= limit <= 64 or len(rewrites) > 3 or not all(
                isinstance(query, str) and query.strip() for query in rewrites):
            raise ValueError("Expected a question, at most three rewrites and a result limit between 1 and 64")
        if not audience or page_ids == []:
            return []
        candidates = [hit for page, hits in self._chunks.items() for hit in hits
                      if _visible(self._pages[page], audience) and not hit.chunk.guidance
                      and (page_id is None or page == page_id) and (page_ids is None or page in page_ids)]
        rankings = [self._ranking(query, candidates, floor) for query in (question, *rewrites)]
        if spread:
            places = {(hit.page_id, hit.chunk.order): hit for ranking in rankings for hit in ranking}
            order = _in_turn([[(hit.page_id, hit.chunk.order) for hit in ranking] for ranking in rankings],
                             {key: key[0] for key in places})
            found = [places[key] for key in order]
        elif len(rankings) > 1:
            places = {(hit.page_id, hit.chunk.order): hit for ranking in rankings for hit in ranking}
            found = [places[key] for key in keywords.rrf(*[[(hit.page_id, hit.chunk.order) for hit in ranking]
                                                          for ranking in rankings])]
        else:
            found = rankings[0]
        # A question about the chosen document itself ("이 문서에서 다루는 내용을 알려주세요.", "이건 뭐야?")
        # shares no word with it; meaning search would still find its closest blocks. Here: its blocks in
        # order. A page_id comes only with a vague follow-up (its query starts with the summary). Any other
        # question that finds nothing in the chosen document goes on to every record, as before.
        about_it = page_id is not None or (page_ids is not None and len(set(page_ids)) == 1 and (
            question.strip() == CONTEXT_QUESTION or is_vague(question)))
        if not found and about_it:
            found = candidates
        return [self._titled(hit) for hit in found[:limit]]

    def neighbors(self, hits: list[Hit], *, audience: frozenset[str], reach: int = 1) -> dict[tuple, Hit]:
        if not 1 <= reach <= 5:
            raise ValueError("Read between one and five blocks around a match")
        found = {}
        for hit in hits:
            page = self._pages.get(hit.page_id)
            if hit.chunk.order is None or page is None or not _visible(page, audience):
                continue
            for near in self._chunks[hit.page_id]:
                if (abs(near.chunk.order - hit.chunk.order) <= reach and not near.chunk.guidance
                        and near.revision == hit.revision):
                    found[(near.page_id, near.revision, near.chunk.order)] = near
        return found

    def resolve(self, hit: Hit, *, audience: frozenset[str]) -> Hit | None:
        page = self._pages.get(hit.page_id)
        if (page is None or not _visible(page, audience) or hit.revision != DEMO_REVISION
                or hit not in self._chunks[hit.page_id]
                or (hit.title is not None and hit.title != page["title"])):
            return None
        return hit

    def resolve_all(self, hits: list[Hit], *, audience: frozenset[str]) -> bool:
        return all(self.resolve(hit, audience=audience) is not None for hit in hits)

    def project_nodes(self, project: str, audience: frozenset[str] | None = None) -> list[dict]:
        return [dict(node) for node in self._nodes.values() if node["project"] == project
                and (audience is None or not audience.isdisjoint(node["audience"]))]

    def put_project_node(self, node: dict):
        if not node.get("project") or not node.get("facet") or node.get("audience") != [node.get("group")]:
            raise ValueError("A node names its project and facet and is written for one audience group")
        self._nodes[(node["project"], node["facet"], node["group"])] = dict(node)


_EXCERPT = re.compile(r'<발췌 번호="(\d+)">\n(.*?)\n</발췌>', re.S)
_LABELS = {facet.label: facet.id for facet in FACETS}


class ScriptedWriter:
    """Stands in for the model when the facet builder runs on demo records.

    For the project and facet named in the request it returns the script's sentences, each citing the
    first excerpt that holds its quote. A sentence whose quote no chosen excerpt holds is left out, and a
    facet with nothing left (or no script) answers "insufficient", as the model would."""

    def __init__(self, script: dict):
        self.script = script

    async def complete(self, messages, max_chars):
        request = messages[-1]["content"]
        project = request.split("\n", 1)[0].removeprefix("프로젝트: ")
        label = request.split("\n", 2)[1].removeprefix("칸: ").split(" — ", 1)[0]
        entry = self.script.get(project, {}).get(_LABELS.get(label, ""), {})
        excerpts = [(int(number), comparable(text)) for number, text in _EXCERPT.findall(request)]

        def cited(items):
            kept = []
            for item in items:
                number = next((n for n, text in excerpts if comparable(item["quote"]) in text), None)
                if number is not None:
                    kept.append({"text": item["text"], "stance": item["stance"],
                                 "evidence": [{"number": number, "quote": item["quote"]}]})
            return kept

        summary = cited(entry.get("summary", []))
        points = [{"label": point["label"], "sentences": kept} for point in entry.get("points", [])
                  if (kept := cited(point["sentences"]))]
        if not summary:
            return json.dumps({"status": "insufficient"})
        return json.dumps({"status": "answered", "summary": summary, "points": points}, ensure_ascii=False)


def load_demo(path: Path | None = None, *, log=lambda line: None) -> tuple[DemoStore, Organization]:
    """The demo store with its project facets already written, and the demo organization."""
    directory = path or DEMO_DIR
    store = DemoStore.load(directory)
    organization = Organization.load(directory / "organization.json")
    script = json.loads((directory / "facets.json").read_text(encoding="utf-8"))["projects"]
    asyncio.run(Builder(store, ScriptedWriter(script), organization, log=log).run())
    return store, organization


_VISITOR = "aims_demo_visitor"
_TOKEN = re.compile(r"[A-Za-z0-9_-]{24,64}")


def _visitor_cookie(scope) -> str | None:
    for name, value in scope.get("headers", ()):
        if name == b"cookie":
            for part in value.decode("latin-1").split(";"):
                key, _, token = part.strip().partition("=")
                if key == _VISITOR and _TOKEN.fullmatch(token):
                    return token
    return None


class DemoVisitors:
    """Gives each browser its own anonymous demo visitor, kept in a cookie.

    Without sign-in, the cookie is what keeps one visitor's conversations (16 at most) apart from
    another's. It is SameSite=Lax: arriving from a link keeps it, but a request another site's page
    sends (fetch, form post) does not carry it, so it is a new visitor and cannot reach anyone's
    conversations. Pages on other aolda.net hosts count as the same site; they are all the club's.
    Nothing private hangs on it; every visitor reads the same made-up records."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        token = _visitor_cookie(scope)
        if token is not None:
            scope["aims.demo_visitor"] = token
            return await self.app(scope, receive, send)
        token = scope["aims.demo_visitor"] = token_urlsafe(24)
        forwarded = dict(scope.get("headers", ())).get(b"x-forwarded-proto", b"").split(b",")[0].strip()
        secure = scope.get("scheme") == "https" or forwarded == b"https"
        cookie = f"{_VISITOR}={token}; Path=/; HttpOnly; SameSite=Lax{'; Secure' if secure else ''}"

        async def sending(message):
            if message["type"] == "http.response.start":
                headers = [*message.get("headers", ()), (b"set-cookie", cookie.encode())]
                if not any(name.lower() == b"cache-control" for name, _ in headers):
                    headers.append((b"cache-control", b"no-store"))  # a shared cache must not hand it on
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, sending)


async def demo_member(request: Request) -> AuthContext | None:
    """The demo visitor DemoVisitors gave this request; a request another site makes is refused."""
    token = request.scope.get("aims.demo_visitor")
    if token is None or request.headers.get("sec-fetch-site") == "cross-site":
        return None
    visitor = sha256(token.encode()).hexdigest()[:16]
    return AuthContext(f"{DEMO_MEMBER}-{visitor}", frozenset(), policy_revision=MEMBER_POLICY,
                       audience=frozenset({"aolda-members"}))