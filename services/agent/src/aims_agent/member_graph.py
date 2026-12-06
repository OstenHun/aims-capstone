"""Organization map of the published Notion library.

The map follows the design's path "organization → workspace → project → document":

- overview:  Aolda, its departments and each department's workspaces (Notion boards)
- workspace: the overview plus the projects of one workspace
- project:   the overview plus one project's documents, newest record first, 60 at a time
- search:    the overview plus documents whose title contains the query, under their projects
- document:  the project page that contains one document, for opening a citation

The server reads every page manifest (no body text) and keeps the list for a short time. Which
workspace a document belongs to comes from its Notion data source and the organization file.
A reader only sees documents of their audience groups; a document outside them is answered exactly
like a missing one. Every view carries the same generation, a hash of that list and the organization,
so an answer and any map view agree on the library version. Questions search every document the
reader may see.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
import re
from threading import Lock
from time import monotonic
from unicodedata import category, normalize
from uuid import UUID

from .graph import CitationBinding, GraphEdge, GraphNode, GraphSnapshot
from .knowledge import AuthContext, KnowledgeFailure
from .member_retrieval import MEMBER_POLICY, _blocking_call, member_citation
from .models import Citation, GraphTarget, Locator
from .project_facets import FACET_IDS, FACETS
from .qdrant_store import QdrantStore

LIBRARY = "aims-notion-library"  # the organization root; the browser recognizes member maps by it
# The question the panel suggests for a selected document.
CONTEXT_QUESTION = "이 문서에서 다루는 내용을 알려주세요."
_PAGE_SIZE = 60  # Documents of one project shown at a time.
_SEARCH_PAGE_SIZE = 40  # Title matches per page; their project nodes use most of the remaining nodes.
_PROJECT_SEARCH_LIMIT = 40
_NODE_LIMIT = 100  # The graph wire's node bound.
_EDGE_LIMIT = 200  # and its edge bound
_BYTE_BUDGET = 120_000  # Below the browser's 131,072-byte limit, with room for headers and escaping.
_SKELETON_LIMIT = 40  # Organization nodes, so every view keeps room for its projects and documents.
# No cache by default: titles and body previews follow a narrowed audience on the very next request.
# A few hundred manifests are read in a few scroll requests; raise this only for much larger libraries.
_CATALOG_SECONDS = 0.0
_SEOUL = timezone(timedelta(hours=9))  # Notion dates without a time zone are the club's local dates.
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


@dataclass(frozen=True)
class Board:
    """A department's workspace in Notion, such as the project board, and its data sources."""
    id: str
    label: str
    summary: str
    department: str
    sources: frozenset[str]
    # What pages without a grouping value are called; a design board has no project property.
    ungrouped: str = "프로젝트 미지정"
    # Its projects open on the six common facets (development team only); others open on their documents.
    facets: bool = False


@dataclass(frozen=True)
class Organization:
    root: str
    departments: tuple[tuple[str, str], ...]  # (id, label) in display order
    boards: tuple[Board, ...]
    unlabelled_board: str  # where documents without a known data source appear
    version: str
    # The question the empty answer panel suggests; it should be answerable from these records.
    example_question: str = "아올다 내부망 WireGuard 신규 접속자는 어떻게 만들어?"

    @classmethod
    def load(cls, path=None) -> "Organization":
        source = files("aims_agent") / "policy" / "organization.json" if path is None else Path(path)
        text = source.read_text(encoding="utf-8")
        data = json.loads(text)
        departments, boards, sources = [], [], set()
        for department in data["departments"]:
            departments.append((department["id"], department["label"]))
            for board in department["boards"]:
                if not isinstance(board["sources"], list):
                    raise ValueError("Workspace sources must be a list of Notion data source IDs")
                # Normalize like the ingestion job, so any spelling of the ID matches its documents.
                board_sources = frozenset(str(UUID(source)) for source in board["sources"])
                if board_sources & sources:
                    raise ValueError("A data source belongs to only one workspace")
                sources |= board_sources
                ungrouped = board.get("ungrouped", "프로젝트 미지정")
                if not isinstance(ungrouped, str):
                    raise ValueError("A workspace's name for ungrouped pages must be text")
                facets = board.get("facets", False)
                if not isinstance(facets, bool):
                    raise ValueError("A workspace's facets setting is true or false")
                boards.append(Board(board["id"], board["label"], board["summary"], department["id"], board_sources,
                                    ungrouped.strip(), facets))
        ids = [identifier for identifier, _ in departments] + [board.id for board in boards]
        if (len(set(ids)) != len(ids) or not all(_ID.fullmatch(identifier) for identifier in ids)
                or data["unlabelled_board"] not in {board.id for board in boards}):
            raise ValueError("Organization IDs must be unique lowercase names and name an existing board")
        labels = [data["root"], *(label for _, label in departments), *(board.label for board in boards),
                  *(board.ungrouped for board in boards)]
        if (1 + len(ids) > _SKELETON_LIMIT or not all(isinstance(text, str) and 0 < len(text.strip()) <= 60 for text in labels)
                or not all(0 < len(board.summary) <= 120 for board in boards)):
            raise ValueError("Keep the organization within 39 departments and workspaces with short names")
        example = data.get("example_question", cls.example_question)
        if not isinstance(example, str) or not 0 < len(example.strip()) <= 200:
            raise ValueError("The example question must be short text")
        return cls(data["root"], tuple(departments), tuple(boards), data["unlabelled_board"],
                   sha256(text.encode()).hexdigest()[:16], example.strip())

    def board_of(self, source: str | None) -> Board:
        return next((board for board in self.boards if source in board.sources),
                    next(board for board in self.boards if board.id == self.unlabelled_board))


_DATASET = "aims-notion"  # the member map's dataset ID


def project_key(board: str, name: str | None) -> str:
    """A stable node ID for a Notion project name within one workspace."""
    return "project:" + sha256(f"{board}\n{name or ''}".encode()).hexdigest()[:20]


def _clean_graph_text(text: str) -> str:
    # Notion rich text may include line breaks and other control characters.
    return "".join(" " if category(char) == "Cc" else char for char in text).strip()


def _plain(text: str | None, fallback: str) -> str:
    return _clean_graph_text((text or "")[:100]) or fallback


def _project_search_name(text: str) -> str:
    return normalize("NFC", " ".join(_clean_graph_text(text).split())).casefold()


def _project_search_label(name: str, key: str) -> str:
    # The normal graph label is capped at 100 characters. Search uses its summary slot so a
    # distinguishing suffix remains readable without changing the graph wire.
    label = _clean_graph_text(name)
    if len(label) <= 300:
        return label
    return f"{label[:140]}…{label[-140:]} ({key[-8:]})"


def _recorded_at(doc: dict) -> float:
    """The record date as a timestamp, so dates and times in different zones sort correctly."""
    value = doc.get("recorded")
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return float("-inf")
    return (moment if moment.tzinfo else moment.replace(tzinfo=_SEOUL)).timestamp()


def _sentences(node: dict | None, point: int | None) -> list[dict]:
    """A facet's own sentences and every point's (point None), or one point's."""
    if not node:
        return []
    points = node.get("points") or []
    if point is not None:
        return list(points[point].get("sentences") or []) if 0 <= point < len(points) else []
    return [*(node.get("summary") or []), *(s for p in points for s in p.get("sentences") or [])]


def _cited(node: dict | None, point: int | None) -> list[str]:
    return list(dict.fromkeys(source["page_id"] for sentence in _sentences(node, point)
                              for source in sentence.get("sources") or []))


def _local_date(stamp: str | None) -> str:
    try:
        return datetime.fromisoformat(stamp).astimezone(_SEOUL).date().isoformat()
    except (TypeError, ValueError):
        return ""


def node_version(node: dict | None) -> str:
    """A short name of a stored node's version, part of its map ID: a report names what the reader saw."""
    version = (node or {}).get("version")
    return sha256(version.encode()).hexdigest()[:8] if isinstance(version, str) and version else "00000000"


def facet_node_id(key: str, facet: str, version: str, point: int | None = None) -> str:
    return f"facet:{key}:{facet}:{version}" if point is None else f"point:{key}:{facet}:{version}:{point}"


_FACET_NODE = re.compile(r"(facet|point):(project:[0-9a-f]{20}):([a-z]+):([0-9a-f]{8})(?::([0-2]))?")


def parse_facet_node_id(value: str):
    """(project, facet, version, point or None) of a facet or point ID, or None for anything else."""
    match = _FACET_NODE.fullmatch(value)
    if match is None or (match[1] == "point") != (match[5] is not None):
        return None
    return match[2], match[3], match[4], None if match[5] is None else int(match[5])


def _current(node: dict, documents: dict[str, dict]) -> bool:
    """Every page the node was built from is still readable by the node's audience group. A node is
    shown whole or not at all: its point names and summaries may draw on any of those pages."""
    group = node.get("group")
    basis = node.get("basis")
    if not isinstance(basis, list) or not basis or not all(isinstance(pair, list) and pair for pair in basis):
        return False  # a node that cannot say what it was built from is not shown
    pages = {pair[0] for pair in basis}
    if not set(_cited(node, None)) <= pages:
        return False
    return all(page in documents and group in (documents[page].get("audience") or ()) for page in pages)


def _compose(sentences: list[dict], numbers: dict[str, int] | None, suffix: str, prefix: str = "") -> str:
    """'(결과) sentence [1] (계획) sentence [2]', fitted to the graph's 300 characters with the suffix.
    Without numbers (no evidence lines shown) the sentences carry no [n]; a page without a number (not
    shown for want of room) is left out of the marks."""
    return _composed(sentences, numbers, suffix, prefix)[0]


def _composed(sentences, numbers, suffix, prefix=""):
    """The composed summary and how many sentences it holds."""
    room = 300 - len(prefix) - len(suffix)
    text = ""
    used = 0
    for sentence in sentences:
        part = f"({sentence['stance']}) {sentence['text']}"
        marks = ",".join(str(numbers[page]) for page in dict.fromkeys(s["page_id"] for s in sentence["sources"])
                         if numbers is not None and page in numbers)
        if marks:
            part += f" [{marks}]"
        joined = f"{text} {part}".strip()
        if len(joined) > room:
            if not text:
                text = part[:room - 1].rstrip() + "…"
                used = 1
            break
        text = joined
        used += 1
    return prefix + text + suffix, used


def _newest_first(documents: list[dict]) -> list[dict]:
    # Documents without a record date go last; ties keep a stable title order.
    by_title = sorted(documents, key=lambda doc: (doc.get("title") or "", doc["page_id"]))
    return sorted(by_title, key=_recorded_at, reverse=True)


class MemberGraph:
    def __init__(self, store: QdrantStore, catalog_seconds: float = _CATALOG_SECONDS,
                 organization: Organization | None = None, reports=None):
        self.store = store
        self.reports = reports  # ReportStore, or None when readers cannot report nodes
        self.organization = Organization.load() if organization is None else organization
        self._catalog_seconds = catalog_seconds
        self._lock = Lock()
        self._cached: tuple[float, list[dict]] | None = None

    def _catalog(self, refresh=False) -> list[dict]:
        with self._lock:
            now = monotonic()
            if refresh or self._cached is None or now - self._cached[0] >= self._catalog_seconds:
                self._cached = (now, _newest_first(self.store.catalog()))
            return self._cached[1]

    def _visible(self, audience, refresh=False) -> list[dict]:
        return [doc for doc in self._catalog(refresh) if not audience.isdisjoint(doc.get("audience") or ())]

    def _snapshot(self, audience, query, page_id, source_version, cursor, expand, facet_source, project_query):
        library = _Library(self.organization, self._visible(audience))
        if page_id is not None:
            return self._document_view(library, audience, page_id, source_version, facet_source)
        if query is not None:
            term = query.casefold()
            matches = [doc for doc in library.documents if term in (doc.get("title") or "").casefold()]
            return library.page(matches, cursor, _SEARCH_PAGE_SIZE)
        if project_query is not None:
            return library.search_projects(project_query)
        if expand is not None and expand.startswith("board:"):
            return library.workspace(expand.removeprefix("board:")), None
        if expand is not None:
            # "docs:<project>" lists a project's documents; a development project itself opens on its facets.
            listing = expand.startswith("docs:")
            key = expand.removeprefix("docs:")
            members = [doc for doc in library.documents if library.project_of(doc) == key]
            if members and not listing and cursor is None and library.has_facets(members[0]):
                view, _ = library.facets(key, members, *self._outline(audience, key))
                return view, None
            if members:
                # The facets stay above an unfolded document list, without their points.
                outline = (key, *self._outline(audience, key)) if library.has_facets(members[0]) else None
                return library.page(members, cursor, _PAGE_SIZE, outline)
        return library.view([]), None

    def _nodes_for(self, audience, key) -> dict[str, dict]:
        """The stored node of each facet this reader may read: one audience group's version, the first
        of the reader's groups that has one."""
        chosen: dict[str, dict] = {}
        for node in sorted(self.store.project_nodes(key, audience), key=lambda node: str(node.get("group"))):
            if node.get("facet") in FACET_IDS and node.get("group") in audience:
                chosen.setdefault(node["facet"], node)
        return chosen

    def _outline(self, audience, key) -> tuple[dict[str, dict], set[str]]:
        """The facet nodes this reader sees and the facets reported since they were written."""
        stored = self._nodes_for(audience, key)
        reported = self.reports.reported(key) if self.reports is not None else set()
        flagged = {facet for facet, node in stored.items()
                   if (key, facet, node.get("group"), node.get("version")) in reported}
        return stored, flagged

    async def report(self, identity: AuthContext, node_id: str) -> str:
        """Record that a reader finds a facet node wrong. Returns "reported" (also when this version was
        reported before), "stale" when a newer version replaced the one the reader saw, or raises
        KnowledgeFailure when there is no such node for this reader."""
        if not identity.active or identity.policy_revision != MEMBER_POLICY or self.reports is None:
            raise KnowledgeFailure()
        parsed = parse_facet_node_id(node_id)
        if parsed is None:
            raise KnowledgeFailure()
        key, facet, version, point = parsed

        def record():
            library = _Library(self.organization, self._visible(identity.audience))
            documents = {doc["page_id"]: doc for doc in library.documents}
            if not any(library.project_of(doc) == key for doc in library.documents):
                raise KnowledgeFailure()
            node = self._nodes_for(identity.audience, key).get(facet)
            if node is None:
                raise KnowledgeFailure()
            if node_version(node) != version:
                return "stale"  # replaced since the reader saw it, whatever it holds now
            if node.get("state") != "written" or not _current(node, documents) or (
                    point is not None and not _sentences(node, point)):
                raise KnowledgeFailure()
            self.reports.add(project=key, facet=facet, group=node["group"], version=node["version"],
                             reported_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            return "reported"

        return await _blocking_call(record)

    def _document_view(self, library, audience, page_id, source_version, facet_source=None):
        # Read the manifest itself: a citation may name a revision newer than the cached list.
        current = self.store.manifest(page_id, audience)
        if current is None or (source_version is not None and current.get("revision") != source_version):
            return library.view([]), None
        if current not in library.documents:
            # The cached list is behind this document. Refresh it and use only the fresh list, so
            # the nodes, edges and generation agree; the document may have left it meanwhile.
            library = _Library(self.organization, self._visible(audience, refresh=True))
            current = next((doc for doc in library.documents if doc["page_id"] == page_id), None)
            if current is None or (source_version is not None and current.get("revision") != source_version):
                return library.view([]), None
        if facet_source is not None:
            return self._facet_document_view(library, audience, current, facet_source), None
        key = library.project_of(current)
        members = [doc for doc in library.documents if library.project_of(doc) == key]
        index = [doc["page_id"] for doc in members].index(page_id)
        start = index - index % _PAGE_SIZE
        outline = (key, *self._outline(audience, key)) if library.has_facets(current) else None
        snapshot, following = library.page(members, members[start]["page_id"] if start else None, _PAGE_SIZE, outline)
        if not any(node.id == "notion:" + page_id for node in snapshot.nodes):
            # A page shrunk to fit the wire may stop before the document; start the page at it instead.
            snapshot, following = library.page(members, page_id, _PAGE_SIZE, outline)
        return snapshot, following

    def _facet_document_view(self, library, audience, document, facet_source):
        parsed = parse_facet_node_id(facet_source)
        if parsed is None:
            return library.view([])
        key = parsed[0]
        members = [item for item in library.documents if library.project_of(item) == key]
        if not members or not library.has_facets(members[0]):
            return library.view([])
        page_id = document["page_id"]
        _, citations = library.facets(key, members, *self._outline(audience, key), evidence_for=(facet_source, page_id))
        if citations is None:
            return library.view([])
        focused = library.view([document])
        target = GraphTarget(kind="node", id="notion:" + page_id)
        return library._snapshot(focused.nodes, focused.edges, [
            CitationBinding(citation=citation, targets=[target]) for citation in citations
        ])

    async def titles(self, identity: AuthContext, page_ids) -> list[tuple[str, str]]:
        """Titles of the given pages this reader may see now, in the given order. Each manifest is read
        directly, so a page whose audience just changed is not offered from the cached list."""
        if not identity.active or identity.policy_revision != MEMBER_POLICY:
            raise KnowledgeFailure()

        def lookup():
            found = []
            for page in page_ids:
                manifest = self.store.manifest(page, identity.audience)
                if manifest is not None:
                    found.append((page, _plain(manifest.get("title"), "제목 없는 문서")))
            return found

        return await _blocking_call(lookup)

    async def scope_pages(self, identity: AuthContext, node_id: str, generation: str | None = None,
                          dataset_id: str | None = None) -> tuple[str, ...] | None:
        """The pages a selected workspace, project or document holds for this reader, or None when
        the selection is something else or was made on a library version that has since changed
        (the whole library is searched then, rather than pages the reader did not see)."""
        if not identity.active or identity.policy_revision != MEMBER_POLICY:
            raise KnowledgeFailure()

        def pages():
            library = _Library(self.organization, self._visible(identity.audience))
            if ((generation is not None and generation != library.generation)
                    or (dataset_id is not None and dataset_id != _DATASET)):
                return None
            if node_id.startswith("notion:"):
                return tuple(doc["page_id"] for doc in library.documents if "notion:" + doc["page_id"] == node_id)
            if node_id.startswith("board:"):
                board = node_id.removeprefix("board:")
                return tuple(doc["page_id"] for doc in library.documents if library.boards[doc["page_id"]].id == board)
            if node_id.startswith(("project:", "docs:project:")):
                key = node_id.removeprefix("docs:")
                return tuple(doc["page_id"] for doc in library.documents if library.project_of(doc) == key)
            parsed = parse_facet_node_id(node_id)
            if parsed is not None:
                # A facet or point is about the documents it cites, as this reader sees them; a version
                # replaced since the reader chose it searches everything instead.
                key, facet, version, point = parsed
                node = self._nodes_for(identity.audience, key).get(facet)
                documents = {doc["page_id"]: doc for doc in library.documents}
                if node is None or node_version(node) != version or not _current(node, documents):
                    return None
                return tuple(page for page in _cited(node, point) if page in documents)
            return None

        return await _blocking_call(pages)

    async def graph_snapshot(self, identity: AuthContext) -> GraphSnapshot:
        snapshot, _ = await self.graph_page(identity)
        return snapshot

    async def graph_page(self, identity: AuthContext, query: str | None = None, page_id: str | None = None,
                         source_version: str | None = None, cursor: str | None = None,
                         expand: str | None = None, facet_source: str | None = None, project_query: str | None = None):
        if not identity.active or identity.policy_revision != MEMBER_POLICY:
            raise KnowledgeFailure()
        return await _blocking_call(lambda: self._snapshot(identity.audience, query, page_id, source_version,
                                                           cursor, expand, facet_source, project_query))


class _Library:
    """One consistent list of documents arranged by the organization."""

    def __init__(self, organization: Organization, documents: list[dict]):
        self.organization = organization
        self.documents = documents
        self.boards = {doc["page_id"]: organization.board_of(doc.get("source")) for doc in documents}
        version = json.dumps([organization.version, documents], sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False).encode()
        self.generation = "notion-" + sha256(version).hexdigest()

    def project_of(self, doc: dict) -> str:
        return project_key(self.boards[doc["page_id"]].id, doc.get("project"))

    def projects(self, documents: list[dict]) -> list[dict]:
        projects: dict[str, dict] = {}
        for doc in documents:
            key = self.project_of(doc)
            entry = projects.setdefault(key, {"key": key, "board": self.boards[doc["page_id"]].id,
                                              "name": doc.get("project"), "count": 0, "latest": None})
            entry["count"] += 1
            if entry["latest"] is None or _recorded_at(doc) > _recorded_at(entry["latest"]):
                entry["latest"] = doc
        # Alphabetical, so a reader can scan for a project by name. Unassigned documents come last.
        return sorted(projects.values(), key=lambda entry: (entry["name"] is None, (entry["name"] or "").casefold()))

    def _skeleton(self):
        """Aolda, its departments and their workspaces, with document counts."""
        org = self.organization
        counts = {board.id: 0 for board in org.boards}
        for doc in self.documents:
            counts[self.boards[doc["page_id"]].id] += 1
        nodes = [GraphNode(id=LIBRARY, label=_plain(org.root, "Aolda"), kind="topic",
                           summary=f"조직 {len(org.departments)}개 · 문서 {len(self.documents)}건", x=400, y=0)]
        edges = []
        for column, (department, label) in enumerate(org.departments):
            boards = [board for board in org.boards if board.department == department]
            total = sum(counts[board.id] for board in boards)
            nodes.append(GraphNode(id="dept:" + department, label=label, kind="topic",
                                   summary=f"활동 공간 {len(boards)}개 · 문서 {total}건", x=column * 200, y=130))
            edges.append(GraphEdge(id="organizes:" + department, source=LIBRARY, target="dept:" + department,
                                   type="organizes", label="조직"))
            for row, board in enumerate(boards):
                connected = f"문서 {counts[board.id]}건" if board.sources or counts[board.id] \
                    else "아직 연결하지 않은 자료"
                nodes.append(GraphNode(id="board:" + board.id, label=board.label, kind="topic",
                                       summary=f"{board.summary} · {connected}", x=column * 200, y=250 + row * 110))
                edges.append(GraphEdge(id="workspace:" + board.id, source="dept:" + department,
                                       target="board:" + board.id, type="workspace", label="활동 공간"))
        return nodes, edges

    def _project_nodes(self, entries, nodes, edges, *, search_results=False):
        for index, entry in enumerate(entries):
            summary = f"문서 {entry['count']}건"
            if entry["latest"] and entry["latest"].get("recorded"):
                summary += f" · 최근 기록 {entry['latest']['recorded'][:10]}"
            if search_results:
                summary = _project_search_label(entry["name"], entry["key"])
            ungrouped = next(board.ungrouped for board in self.organization.boards if board.id == entry["board"])
            nodes.append(GraphNode(id=entry["key"], label=_plain(entry["name"], ungrouped), kind="project",
                                   summary=summary, x=(index % 6) * 200, y=400 + (index // 6) * 120))
            edges.append(GraphEdge(id="includes:" + entry["key"], source="board:" + entry["board"],
                                   target=entry["key"], type="includes", label="프로젝트"))

    def workspace(self, board: str) -> GraphSnapshot:
        nodes, edges = self._skeleton()
        members = [doc for doc in self.documents if self.boards[doc["page_id"]].id == board]
        # The workspace node is in the skeleton; a reader opening an empty one sees only that.
        self._project_nodes(self.projects(members)[:_NODE_LIMIT - len(nodes)], nodes, edges)
        return self._snapshot(nodes, edges, [])

    def search_projects(self, query: str) -> tuple[GraphSnapshot, str | None]:
        """Find named projects across the visible workspaces, keeping an exact name first."""
        term = _project_search_name(query)
        matches = []
        for entry in self.projects(self.documents):
            name = _project_search_name(entry["name"] or "")
            if name and term and term in name:
                rank = 0 if name == term else 1 if name.startswith(term) else 2
                matches.append((rank, name, entry["key"], entry))
        matches.sort(key=lambda item: item[:3])
        nodes, edges = self._skeleton()
        limit = min(_PROJECT_SEARCH_LIMIT, _NODE_LIMIT - len(nodes))
        self._project_nodes([entry for _, _, _, entry in matches[:limit]], nodes, edges, search_results=True)
        return self._snapshot(nodes, edges, []), "limited" if len(matches) > limit else None

    def has_facets(self, doc: dict) -> bool:
        """A named project of a development workspace opens on the six facets."""
        return self.boards[doc["page_id"]].facets and bool((doc.get("project") or "").strip())

    def _document_node(self, doc: dict, index: int) -> GraphNode:
        page = doc["page_id"]
        details = [_plain(doc.get("project"), self.boards[page].ungrouped), _plain(doc.get("doc_type"), ""),
                   (doc.get("recorded") or "")[:10], _plain(doc.get("status"), "")]
        summary = " · ".join(part for part in details if part)
        if doc.get("preview"):
            # Titles such as "0315 회의" say little; the opening lines tell a reader what is inside.
            summary = (summary + " — " + " ".join(doc["preview"].split()))[:300]
        return GraphNode(id="notion:" + page, label=_plain(doc.get("title"), f"제목 없는 문서 {page[:8]}"),
                         kind="document", summary=summary, x=(index % 4) * 190, y=560 + (index // 4) * 120)

    def facets(self, key: str, members: list[dict], stored: dict[str, dict], flagged: set[str], *,
               evidence_for: tuple[str, str] | None = None) -> tuple[GraphSnapshot, tuple[Citation, ...] | None]:
        """A development project with its six facets in fixed order, each facet's sub-points, the
        documents they cite, and the project's document list folded into one node.

        Every summary sentence ends with the numbers of the documents it cites; the edges to those
        documents carry the same numbers. A facet reported since it was written says so first. Cited
        documents are shown as far as the wire allows; the facets and points always are."""
        visible = {doc["page_id"]: doc for doc in self.documents}
        entry = next(entry for entry in self.projects(members) if entry["key"] == key)
        latest = (entry["latest"] or {}).get("recorded") or ""
        size = _NODE_LIMIT
        allowed = None  # every cited page at first; then only those the wire has room for
        while True:
            nodes, edges = self._skeleton()
            self._project_nodes([entry], nodes, edges)
            nodes.append(GraphNode(id="docs:" + key, label=f"문서 {entry['count']}건 · 날짜순", kind="topic",
                                   summary=f"최근 기록 {latest[:10]} · 누르면 날짜순 목록이 펼쳐집니다" if latest
                                   else "누르면 날짜순 목록이 펼쳐집니다", x=1200, y=520))
            edges.append(GraphEdge(id="folded:" + key, source=key, target="docs:" + key, type="folded",
                                   label="문서 목록"))
            evidence = self._facet_nodes(key, stored, flagged, nodes, edges, points=True, allowed=allowed,
                                         evidence_for=evidence_for)
            pages = list(dict.fromkeys(page for _, page, _, _ in evidence))
            shown = pages[:max(0, min(size, _NODE_LIMIT - len(nodes)))]
            if allowed is None and len(shown) < len(pages):
                # Number again over only the documents shown, so every [n] has its line.
                allowed = set(shown)
                continue
            for index, page in enumerate(shown):
                nodes.append(self._document_node(visible[page], index))
            lines = [(source, page, number, citations) for source, page, number, citations in evidence if page in shown]
            room = _EDGE_LIMIT - len(edges)
            for source, page, number, _ in lines[:room]:
                line = sha256(f"{source}\n{page}".encode()).hexdigest()[:24]
                edges.append(GraphEdge(id="evidence:" + line, source=source, target="notion:" + page,
                                       type="evidence", label=f"근거 {number}"))
            snapshot = self._snapshot(nodes, edges, [])
            # Every [n] needs its line: too many lines for the wire counts as too big, like the bytes.
            fits = len(lines) <= room
            if (fits and len(snapshot.model_dump_json().encode()) <= _BYTE_BUDGET) or not shown:
                citations = next((locations for source, page, _, locations in lines if (source, page) == evidence_for), None)
                return snapshot, citations
            # Long titles and previews outgrow the wire: fewer cited documents, never fewer facets.
            size = len(shown) * 3 // 4
            allowed = set(pages[:size])

    def _facet_nodes(self, key, stored, flagged, nodes, edges, *, points: bool,
                     allowed: set[str] | None = None, evidence_for: tuple[str, str] | None = None
                     ) -> list[tuple[str, str, int, tuple[Citation, ...]]]:
        """Append the six facet nodes (and their points) under the project. Returns the evidence links
        (source node, page, number, exact citations) of the summaries shown; none without points, where the summaries
        carry no numbers either."""
        documents = {doc["page_id"]: doc for doc in self.documents}
        evidence: list[tuple[str, str, int, tuple[Citation, ...]]] = []

        def numbering(sentences: list[dict]) -> dict[str, int] | None:
            if not points:
                return None
            numbers: dict[str, int] = {}
            for sentence in sentences:
                for page in dict.fromkeys(item["page_id"] for item in sentence["sources"]):
                    if page not in numbers and (allowed is None or page in allowed):
                        numbers[page] = len(numbers) + 1
            return numbers

        def summarize(source: str, sentences: list[dict], suffix: str, prefix: str = "") -> str:
            """The summary that fits, numbered and linked only for the sentences it holds."""
            while True:
                numbers = numbering(sentences)
                composed, used = _composed(sentences, numbers, suffix, prefix)
                if used >= len(sentences):
                    break
                sentences = sentences[:max(1, used)]
            for page, number in (numbers or {}).items():
                locations: dict[str, Citation] = {}
                if (source, page) == evidence_for:
                    # The numbered document can outlive the revision the summary cited.
                    revision = documents[page]["revision"]
                    for sentence in sentences[:max(1, used)]:
                        for item in sentence["sources"]:
                            if item["page_id"] == page and item.get("revision") == revision:
                                locator = Locator(block_id=item["block_id"], start=item["start"], end=item["end"])
                                citation = member_citation(page, revision, locator)
                                locations[citation.evidence_id] = citation
                evidence.append((source, page, number, tuple(locations.values())))
            return composed

        for facet in FACETS:
            node = stored.get(facet.id)
            version = node_version(node)
            facet_id = facet_node_id(key, facet.id, version)
            date = _local_date((node or {}).get("generated_at"))
            suffix = f" · 기준 {date}" if date else ""
            written = node is not None and node.get("state") == "written"
            summary_sentences = list(node.get("summary") or []) if written else []
            found = [(p.get("label"), list(p.get("sentences") or [])) for p in (node.get("points") or [])] if written else []
            if node is None:
                summary = "아직 만들지 않았습니다. 매주 일요일 새벽에 기록을 읽고 만듭니다."
            elif node.get("state") == "withdrawn":
                summary = "기록 없음 — 틀렸다는 신고가 이어져 내렸고, 사람이 확인하고 있습니다" + suffix
            elif written and not _current(node, documents):
                # A page it was built from left this group's reach; hide the whole version until the rebuild.
                summary = "근거 문서가 바뀌어 다음 갱신에서 다시 만듭니다" + suffix
                summary_sentences, found = [], []
            elif not summary_sentences and not found:
                summary = "기록 없음 — 이 프로젝트 문서에서 이 항목의 근거를 찾지 못했습니다" + suffix
            else:
                # Without checked summary sentences, each point's first sentence speaks for the facet.
                lead = summary_sentences or [sentences[0] for _, sentences in found if sentences]
                prefix = "신고됨 · 다음 갱신에서 다시 만듭니다 — " if facet.id in flagged else ""
                summary = summarize(facet_id, lead, suffix, prefix)
            nodes.append(GraphNode(id=facet_id, label=facet.label, kind="facet", summary=summary, x=0, y=700))
            edges.append(GraphEdge(id=f"has-facet:{key}:{facet.id}", source=key, target=facet_id,
                                   type="facet", label="공통 항목"))
            for index, (label, sentences) in enumerate(found[:3] if points else []):
                point_id = facet_node_id(key, facet.id, version, index)
                nodes.append(GraphNode(id=point_id, label=_plain(label, "세부 항목")[:30], kind="point",
                                       summary=summarize(point_id, sentences, suffix),
                                       x=40, y=820 + index * 100))
                # The line names the version too: a rebuilt point at the same place is a different item.
                edges.append(GraphEdge(id="has-" + point_id, source=facet_id, target=point_id,
                                       type="point", label="세부 항목"))
        return evidence

    def view(self, shown: list[dict], outline=None) -> GraphSnapshot:
        """The skeleton, the projects of the shown documents and the documents themselves. outline is
        (project, stored nodes, reported facets) of a development project, whose facets stay on top."""
        nodes, edges = self._skeleton()
        present = {self.project_of(doc) for doc in shown}
        self._project_nodes([entry for entry in self.projects(self.documents) if entry["key"] in present],
                            nodes, edges)
        if outline is not None and outline[0] in present:
            self._facet_nodes(*outline, nodes, edges, points=False)
        bindings = []
        for index, doc in enumerate(shown):
            page = doc["page_id"]
            node_id = "notion:" + page
            edge_id = "contains:" + page
            nodes.append(self._document_node(doc, index))
            edges.append(GraphEdge(id=edge_id, source=self.project_of(doc), target=node_id,
                                   type="contains", label="프로젝트 문서"))
            if doc.get("first_locator") is not None:
                locator = Locator.model_validate(doc["first_locator"])
                # The graph wire bounds locators more tightly than the search wire.
                if locator.end <= 4000:
                    bindings.append(CitationBinding(citation=member_citation(page, doc["revision"], locator),
                                                    targets=[GraphTarget(kind="node", id=node_id),
                                                             GraphTarget(kind="edge", id=edge_id)]))
        return self._snapshot(nodes, edges, bindings)

    def page(self, selected: list[dict], cursor: str | None, size: int, outline=None):
        start = 0
        if cursor is not None:
            positions = [i for i, doc in enumerate(selected) if doc["page_id"] == cursor]
            if not positions:
                # The document left the list since the previous page; the reader reopens the project.
                raise KnowledgeFailure()
            start = positions[0]
        # Long titles or many distinct projects can outgrow the wire; show fewer and page on.
        while True:
            shown = selected[start:start + size]
            try:
                snapshot = self.view(shown, outline)
            except ValueError:  # more nodes than the wire allows
                snapshot = None
            if snapshot is not None and len(snapshot.model_dump_json().encode()) <= _BYTE_BUDGET:
                break
            if size == 1:
                raise KnowledgeFailure()
            size = max(1, size * 3 // 4)
        following = selected[start + size]["page_id"] if len(selected) > start + size else None
        return snapshot, following

    def _snapshot(self, nodes, edges, bindings) -> GraphSnapshot:
        return GraphSnapshot(dataset_id=_DATASET, generation=self.generation,
                             nodes=nodes, edges=edges, bindings=bindings,
                             example_question=self.organization.example_question,
                             context_question=CONTEXT_QUESTION)
