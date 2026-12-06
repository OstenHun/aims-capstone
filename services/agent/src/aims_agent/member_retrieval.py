"""Member-gateway authentication and read-only retrieval of published Notion chunks."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, is_dataclass, replace
from functools import partial
from hashlib import sha256
import hmac
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from fastapi import Request

from .knowledge import AuthContext, KnowledgeFailure
from .models import Citation, Locator
from .retrieval import Result, is_follow_up

MEMBER_POLICY = "aims-all-members-v1"
DEFAULT_AUDIENCE = "aolda-members"
_GROUP = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_MEMBER = re.compile(r"[a-zA-Z0-9_@.:-]{1,200}")


@dataclass(frozen=True)
class MemberRoster:
    """Audience groups of each member. A member not listed belongs to the default groups.

    The file is JSON: {"default": ["aolda-members"], "members": {"member-id": ["aolda-members", "aolda-leads"]}}.
    When a login gateway is added, only the member identifier changes; this lookup stays.
    """
    default: frozenset[str] = frozenset({DEFAULT_AUDIENCE})
    members: dict[str, frozenset[str]] = field(default_factory=dict)

    @classmethod
    def from_file(cls, path: str | Path) -> "MemberRoster":
        def unique(pairs):
            keys = [key for key, _ in pairs]
            if len(set(keys)) != len(keys):
                raise ValueError("The roster names a member or a setting twice")
            return dict(pairs)

        data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique)
        if not isinstance(data, dict):
            raise ValueError("The roster is a JSON object with default and members")

        def groups(value):
            if not isinstance(value, list) or not all(isinstance(g, str) and _GROUP.fullmatch(g) for g in value):
                raise ValueError("Roster groups must be lists of lowercase names such as aolda-members")
            return frozenset(value)

        members = data.get("members", {})
        if set(data) - {"default", "members"} or not isinstance(members, dict) or not all(
                isinstance(member, str) and _MEMBER.fullmatch(member) for member in members):
            raise ValueError("The roster has only default and members, keyed by gateway member IDs")
        return cls(groups(data.get("default", [])), {member: groups(value) for member, value in members.items()})

    def groups(self, member: str) -> frozenset[str]:
        return self.members.get(member, self.default)


def member_authenticator(key: str, origin: str, roster: MemberRoster | None = None):
    roster = MemberRoster() if roster is None else roster
    if len(key) < 32 or not key.isascii() or not key.isprintable():
        raise ValueError("AIMS_MEMBER_GATEWAY_KEY requires at least 32 printable ASCII characters")
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or origin != f"https://{parsed.netloc}"):
        raise ValueError("AIMS_PUBLIC_ORIGIN must be an HTTPS origin without a path")

    async def authenticate(request: Request):
        keys = request.headers.getlist("x-aims-gateway-key")
        principals = request.headers.getlist("x-aims-member-id")
        origins = request.headers.getlist("origin")
        if (len(keys) != 1 or not hmac.compare_digest(keys[0].encode(), key.encode())
                or len(principals) != 1 or not _MEMBER.fullmatch(principals[0])
                or (origins and origins != [origin]) or request.headers.get("sec-fetch-site") == "cross-site"):
            return None
        return AuthContext(principals[0], frozenset(), policy_revision=MEMBER_POLICY,
                           audience=roster.groups(principals[0]))

    return authenticate


async def _blocking_call(operation):
    # Cancelling a thread does not interrupt its socket. Retain the provider task
    # (and its capacity slot) until the bounded store operation actually finishes.
    pending = asyncio.create_task(asyncio.to_thread(operation))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        await pending
        raise


def member_citation(page_id: str, revision: str, locator: Locator) -> Citation:
    location = [page_id, revision, locator.block_id, locator.start, locator.end]
    evidence_id = "E-" + sha256(json.dumps(location, separators=(",", ":")).encode()).hexdigest()
    return Citation(evidence_id=evidence_id, source_id="notion:" + page_id,
                    source_version=revision, locator=locator)


# Words that only point back at an earlier answer. A question made of these alone,
# such as "그건 왜 그렇게 했어?", names no subject of its own.
_POINTING = frozenset("""그건 그거 그게 그걸 그것 그것은 그것을 이건 이거 이게 이걸 저건 저거 그때 거기 거기서 여기서 그럼 그러면
    왜 어떻게 뭐 뭐야 무엇 언제 누가 어디 어디서 그렇게 이렇게 저렇게 했어 했어요 했나요 했지 했는데 한 거야 거예요 된 됐어
    됐나요 되었나요 해 해요 하는 하나요 건데 이유 결정 내용 근거""".split())


# Verb forms that only refer back ("그랬어", "했던", "됐는데") point too.
_POINTING_VERBS = ("그랬", "그런", "했", "됐", "되었", "하게")


def is_vague(question: str) -> bool:
    """A follow-up question with no subject of its own."""
    words = [word for word in (word.strip("?!.,~ ") for word in question.split()) if word]
    return is_follow_up(question) or (bool(words) and all(
        word in _POINTING or word.startswith(_POINTING_VERBS) for word in words))


@dataclass(frozen=True)
class EvidencePlan:
    """How many search candidates to read and how many excerpts to keep."""
    candidates: int = 1
    keep: int = 1
    min_chars: int = 1  # shorter excerpts (a heading, one word) are not evidence
    per_page: int = 1
    context: bool = False  # read the blocks right before and after each match
    group_chars: int = 1600  # one match with its neighbours
    spread: bool = False  # many documents, one excerpt each, each search query's best documents in turn
    reach: int = 1  # how many blocks on each side of a match may be read with it


SINGLE_EXCERPT = EvidencePlan()
# Generated answers: eight candidates leave room after removing headings and repeats; four excerpts
# are the most one answer can cite, and two per page keep a decision and its reason together.
# The blocks around a match give a heading found alone the text under it. Four groups of 1,600
# characters stay within the run's excerpt budget.
GENERATED = EvidencePlan(candidates=8, keep=4, min_chars=30, per_page=2, context=True)
# A question that gathers several records ("스토리지 이슈가 있었어?"): ten documents, one short group each
# (ten of 500 characters plus their heading lines stay within the same budget), read up to three blocks
# around the match because a record's first lines are often short; the answer gives one line per document
# it can use.
LISTING = EvidencePlan(candidates=24, keep=10, min_chars=30, per_page=1, context=True, group_chars=500, spread=True,
                       reach=3)

# Questions that ask for several records rather than one fact. Asking for all of them or in the plural
# ("모두", "장애들") always does. Asking whether something happened or what there is ("~가 있었어?", "뭐가
# 있어?") does unless the question asks one detail of it ("장애가 있었던 날짜가 언제야?"). "되어 있어?" (how
# something is set up) asks about one thing and is left out.
_ALL = re.compile(r"목록|모두|전부|[가-힣]들(?:을|이|은|도|만)?(?=[\s?.!,]|$)")
_EXISTS = re.compile(r"있었(?:어|나|니|는지|던|습니까|을까)|(?:뭐|무엇|무슨\s?\S*)[가이]?\s?있(?:어|나|니|을까|는지|습니까)"
                     r"|어떤\s?(?:것|게|거|\S+[이가])\s?있|사례|종류")
_ONE_DETAIL = re.compile(r"언제|왜|누가|누구|어디|얼마|몇|이유|원인|날짜|방법|담당자|담당\s?팀")


def is_listing(question: str) -> bool:
    return bool(_ALL.search(question)) or (bool(_EXISTS.search(question)) and not _ONE_DETAIL.search(question))

# Template sections that answer a kind of question first (D8), by words in the question.
_INTENTS = ((("왜", "이유", "결정", "선택", "정했", "정한"), frozenset({"결정 사항", "회의 안건"})),
            (("뭐", "무엇", "어떤", "소개", "개요", "요약", "목표"),
             frozenset({"TL;DR", "BRIEF", "작업 요약", "초기 기획서", "활동 진행과정"})),
            (("회고", "아쉬", "배운", "좋았", "느낀"), frozenset({"활동회고"})))


def preferred_sections(question: str) -> frozenset[str]:
    return frozenset().union(*(sections for words, sections in _INTENTS if any(word in question for word in words)))


@dataclass(frozen=True)
class Excerpt:
    """One published block excerpt and the citation that points at exactly it."""
    citation: Citation
    text: str
    hit: object


@dataclass(frozen=True)
class Evidence:
    """A matched excerpt with the blocks around it, in page order (the match included)."""
    main: Excerpt
    blocks: tuple[Excerpt, ...]
    heading: str = ""
    title: str = ""  # the document title, when the search read it

    @property
    def body(self) -> str:
        return "\n".join(block.text for block in self.blocks)

    @property
    def text(self) -> str:
        """What the model reads. The document title and heading path help it place the excerpt (a list
        answer judges each document by it); the line is cut short so the groups fit the budget."""
        place = " › ".join(part for part in (" ".join(self.title.split()), self.heading) if part)
        return f"[{place[:100]}]\n{self.body}" if place else self.body


def _excerpt(hit, most: int = 2000) -> Excerpt:
    try:
        canonical = str(UUID(hit.page_id)), str(UUID(hit.chunk.block_id))
    except (AttributeError, TypeError, ValueError):
        raise KnowledgeFailure("invalid_provenance") from None
    if canonical != (hit.page_id, hit.chunk.block_id) or not hit.chunk.text:
        raise KnowledgeFailure("invalid_provenance")
    # The wire format accepts at most 2,100 Unicode code points per part. The
    # published locator describes precisely the excerpt, even for long chunks.
    text = hit.chunk.text[:min(most, 2000)]
    return Excerpt(member_citation(hit.page_id, hit.revision, Locator(
        block_id=hit.chunk.block_id, start=hit.chunk.start, end=hit.chunk.start + len(text))), text, hit)


def _single(hit) -> Evidence:
    excerpt = _excerpt(hit)
    return Evidence(excerpt, (excerpt,))


def _group(hit, around, limit: int = 1600, reach: int = 1) -> Evidence:
    """The match and the published blocks near it, nearest first, as long as they fit in one excerpt
    group. A match longer than the group is cut to it, and its citation covers exactly the part read."""
    main = _excerpt(hit, limit)
    order = getattr(hit.chunk, "order", None)
    chosen = {0: main}
    if order is not None:
        # At each distance the block after a match first: a heading's body follows it, and must not be
        # crowded out by the paragraph before it.
        for offset in (step * side for step in range(1, reach + 1) for side in (1, -1)):
            neighbour = around.get((hit.page_id, hit.revision, order + offset))
            if neighbour is not None and sum(len(block.text) for block in chosen.values()) + len(
                    neighbour.chunk.text) <= limit:
                chosen[offset] = _excerpt(neighbour)
    return Evidence(main, tuple(chosen[offset] for offset in sorted(chosen)), getattr(hit.chunk, "heading", "") or "")


def _choose_groups(hits, around, plan: EvidencePlan) -> list[Evidence]:
    """Up to plan.keep groups long enough to answer from, plan.per_page at most from one page, no two alike.

    A short heading does not use up its page's share before the text under it is counted, and two pages
    that share a heading such as "BRIEF" are told apart by what follows it."""
    groups, per_page, seen = [], {}, set()
    for hit in hits:
        if per_page.get(hit.page_id, 0) >= plan.per_page:
            continue
        if not plan.spread and is_dataclass(hit) and getattr(hit, "title", None) is not None:
            # Only a list answer shows the title, so only its title is checked again before publishing.
            hit = replace(hit, title=None)
        group = _group(hit, around, plan.group_chars, plan.reach) if plan.context else _single(hit)
        if plan.spread:
            # A list answer judges each document by what it is; other answers read the text only.
            group = replace(group, title=getattr(hit, "title", None) or "")
        # In a list, two documents with the same text but different titles (a real outage and a drill)
        # are different records.
        text = " ".join(group.body.split())
        key = (" ".join(group.title.split()), text) if plan.spread else text
        if len(text) >= plan.min_chars and key not in seen:
            seen.add(key)
            groups.append(group)
            per_page[hit.page_id] = per_page.get(hit.page_id, 0) + 1
        if len(groups) == plan.keep:
            break
    return groups


@dataclass
class _Search:
    """One member question's search, shared by the pass over a selection and the pass over everything."""
    store: object
    call_knowledge: object
    plan: EvidencePlan
    query: str
    audience: frozenset[str]
    page_id: str | None
    preferred: frozenset[str]
    rewrites: tuple[str, ...] = ()  # further search queries for the same question
    reached: list[str] = field(default_factory=list)  # pages searched, suggested when none of them answers

    async def groups(self, pages: tuple[str, ...] | None) -> list[Evidence]:
        """Evidence groups from the given pages, or from everything the reader may see."""
        hits = await self._candidates(pages)
        around = await self._neighbours(hits)
        return _choose_groups(hits, around, self.plan)

    async def _candidates(self, pages):
        within = {"page_ids": list(pages)} if pages is not None else {}
        if self.rewrites or self.plan.spread:
            # Stores without these options keep working for single answers.
            within.update(rewrites=self.rewrites, spread=self.plan.spread)
        hits = await self.call_knowledge(_blocking_call, partial(
            self.store.search, self.query, audience=self.audience, page_id=self.page_id,
            limit=self.plan.candidates, **within))
        # A section that answers this kind of question comes first; search order is kept otherwise. A list
        # keeps the order its documents were taken in, so every search query keeps its best documents.
        if not self.plan.spread:
            hits = sorted(hits, key=lambda hit: getattr(hit.chunk, "section", None) not in self.preferred)
        hits = [hit for hit in hits if (getattr(hit.chunk, "text", "") or "").strip()]
        self.reached.extend(hit.page_id for hit in hits)
        return hits

    async def _neighbours(self, hits):
        if not self.plan.context or not hits:
            return {}
        reach = {"reach": self.plan.reach} if self.plan.reach > 1 else {}
        return await self.call_knowledge(_blocking_call, partial(
            self.store.neighbors, hits, audience=self.audience, **reach))

    async def verify(self, evidence: list[Evidence]):
        """Every block is still published and readable as found, before the model reads any of it."""
        blocks = [block.hit for group in evidence for block in group.blocks]
        if self.plan.context:
            if not await self.call_knowledge(_blocking_call, partial(
                    self.store.resolve_all, blocks, audience=self.audience)):
                raise KnowledgeFailure("invalid_provenance")
            return
        for hit in blocks:
            current = await self.call_knowledge(_blocking_call, partial(
                self.store.resolve, hit, audience=self.audience))
            if current != hit:
                raise KnowledgeFailure("invalid_provenance")


async def member_evidence(store, turn, call_knowledge, plan: EvidencePlan = SINGLE_EXCERPT,
                          scope: tuple[str, ...] | None = None, rewrites: tuple[str, ...] = ()):
    """Search, choose and verify excerpts within the member's audience.

    scope lists the pages of a workspace, project or document the reader selected on the map; it is
    searched first and the whole library only when it holds nothing usable. A generated answer uses at
    most four knowledge calls here: the search (twice with a scope), the neighbouring blocks, and one
    check of every block before the model reads them."""
    conversation = turn.conversation
    question = turn.question
    # "이건 뭐야?" about something the reader selected is about that selection, not the previous answer.
    # An empty selection still answers "nothing here".
    pointed = is_vague(question) and scope is not None
    follow_up = is_vague(question) and not pointed
    if follow_up and not conversation.decisions:
        return Result("needs_clarification", False, (),
                      clarification_question="어떤 문서나 주제에 대한 질문인지 알려 주세요."), []
    page_id = conversation.decisions[0] if follow_up else None
    query = f"{conversation.summary}\n{question}" if follow_up else question
    preferred = preferred_sections(question) if plan.context else frozenset()
    search = _Search(store, call_knowledge, plan, query=query, audience=turn.identity.audience,
                     page_id=page_id, preferred=preferred, rewrites=() if follow_up else tuple(rewrites))

    in_selection = scope is not None and not follow_up
    evidence = await search.groups(scope if in_selection else None)
    from_selection = in_selection and bool(evidence)
    if in_selection and not evidence and not pointed:
        # Nothing usable in the selection: everything the reader may see, as the question box says.
        evidence = await search.groups(None)
    if not evidence:
        if follow_up:
            turn.topic_summary = conversation.summary
        return Result("no_results", follow_up, (page_id,) if page_id else (),
                      nearby=tuple(dict.fromkeys(search.reached))[:3]), []
    if page_id is not None and any(group.main.hit.page_id != page_id for group in evidence):
        raise KnowledgeFailure("invalid_provenance")
    await search.verify(evidence)
    turn.topic_summary = conversation.summary if follow_up else question
    pages = tuple(dict.fromkeys(group.main.hit.page_id for group in evidence))
    return Result("ok", follow_up, pages, selected_node_id=evidence[0].main.hit.page_id,
                  scoped=from_selection and not pointed), evidence
