"""Read-only routing over the product's bundled synthetic source blocks."""
from collections.abc import Iterable
from dataclasses import dataclass
from importlib.resources import files
import json
import re
from typing import Literal
import unicodedata

from .models import Evidence, Source

Status = Literal["ok", "needs_clarification", "no_match", "no_results", "error"]
_TERMS = re.compile(r"[^\W_]+")
_PARTICLES = (
    "으로부터", "에서는", "에게서", "이라면", "이라고", "하는", "에서", "으로", "까지", "처럼",
    "이나", "이며", "에는", "부터", "하고", "이랑", "만", "도", "와", "과", "은", "는", "이", "가", "을", "를", "의", "에",
)
_FOLLOW_UP = re.compile(
    r"\s*(?:(?:그럼|그러면)\s+)?(?:그\s*)?(?:이유|근거|결정|후보|내용)(?:은|는|이|가|을|를)?"
    r"(?:\s*(?:뭐(?:야|예요|죠|인가요|였(?:지|나요|죠|어요))?"
    r"|무엇(?:인가요|인지요?|이죠|입니까|이었(?:나요|죠|습니까))?"
    r"|어떻게(?:\s*(?:됐나요|되나요|되었습니까|되는지))?"
    r"|알려\s*(?:줘(?:요)?|주세요|주실래요)))?[?!.\s]*"
)


def is_follow_up(question: str) -> bool:
    return bool(_FOLLOW_UP.fullmatch(question))


def terms(text: str, normalize_korean: bool) -> frozenset[str]:
    words = _TERMS.findall(unicodedata.normalize("NFKC", text).casefold())
    tokens = set(words)
    if normalize_korean:
        for word in words:
            if not word.endswith(_PARTICLES):
                continue
            for suffix in _PARTICLES:
                if len(word) - len(suffix) >= 2 and word.endswith(suffix):
                    tokens.add(word[:-len(suffix)])
                    break
    return frozenset(tokens)


@dataclass(frozen=True)
class Context:
    summary: str = ""
    latest_user_prompt: str = ""
    pending_question: str = ""


@dataclass(frozen=True)
class Result:
    status: Status
    is_context_persist: bool | None
    decisions: tuple[str, ...]
    selected_node_id: str | None = None
    documents: tuple[Source, ...] = ()
    clarification_question: str | None = None
    error_code: str | None = None
    pending_question: str = ""
    nearby: tuple[str, ...] = ()  # pages searched without an answer, to suggest to the reader
    scoped: bool = False  # the evidence came from the reader's selection, not the whole library


@dataclass(frozen=True)
class Topic:
    id: str
    parent: str
    signals: tuple[frozenset[str], ...]
    context_term: str
    evidence: Evidence
    source: Source


class RetrievalIndex:
    def __init__(
        self, topics: Iterable[Topic], project_names: dict[str, str],
        *, policy_revision: str, normalize_korean: bool = True, tie_margin: int = 0,
    ):
        if type(tie_margin) is not int or not 0 <= tie_margin <= 2:
            raise ValueError("tie_margin must be between 0 and 2")
        self.topics = {item.id: item for item in topics}
        self.sources = {(item.source.source_id, item.source.source_version, item.source.block_id): item
                        for item in self.topics.values()}
        self.projects = {key: terms(names, False) for key, names in project_names.items()}
        self.policy_revision = policy_revision
        self.normalize_korean = normalize_korean
        self.tie_margin = tie_margin

    @classmethod
    def synthetic(cls, *, normalize_korean: bool = True, tie_margin: int = 0):
        pack = json.loads(files("aims_agent").joinpath("fixtures/synthetic.json").read_text(encoding="utf-8"))
        evidence = {
            row["evidence"]["locator"]["block_id"]: row["evidence"] for row in pack["graph_evidence"]
        }
        evidence.update({row["locator"]["block_id"]: row for row in pack["bundle"]["evidence"]})
        specs = {
            "synthetic-block-goal": ("goal", "project-test", ("목표", "검증", "테스트 목적", "테스트 프로젝트")),
            "synthetic-block-retention": ("retention", "project-ams",
                                          ("Thanos", "Prometheus", "장기 저장", "장기저장", "장기 보존", "장기보존", "메트릭 보존")),
            "synthetic-block-market": ("market", "project-ams",
                                       ("Cytoscape", "렌더러", "시장 조사", "시장조사", "경쟁 제품")),
            "synthetic-block-search": ("search", "project-ams",
                                       ("OpenSearch", "RAG", "검색", "검색 인프라")),
        }
        topics = []
        for raw in pack["sources"]:
            source = Source.model_validate(raw)
            topic_id, parent, aliases = specs[source.block_id]
            topics.append(Topic(topic_id, parent, tuple(terms(alias, False) for alias in aliases), aliases[0],
                                Evidence.model_validate(evidence[source.block_id]), source))
        return cls(topics, {"project-ams": "AMS", "project-test": "테스트"},
                   policy_revision=pack["bundle"]["policy_revision"],
                   normalize_korean=normalize_korean, tie_margin=tie_margin)

    def route_and_retrieve(self, question: str, context: Context, decisions: tuple[str, ...]) -> Result:
        project = decisions[0] if decisions else None
        leaf = self.topics.get(decisions[1]) if len(decisions) == 2 else None
        if len(decisions) > 2 or (decisions and project not in self.projects) or (
            len(decisions) == 2 and (leaf is None or leaf.parent != project)
        ):
            return Result("error", None, (), error_code="INVALID_PATH")

        query = question
        if not context.pending_question and project and context.summary and is_follow_up(context.latest_user_prompt or question):
            query = context.summary
        reply_words = terms(query, self.normalize_korean)
        words = reply_words
        reply_projects = self._named_projects(reply_words)
        named = reply_projects
        scope_only = len(named) == 1 and self._scope_only(query, next(iter(named)))
        pending_question = question
        resumed_clarification = False
        if context.pending_question:
            pending_words = terms(context.pending_question, self.normalize_korean)
            pending_projects = self._named_projects(pending_words)
            if not named or len(named) == 1 and (not pending_projects or named & pending_projects):
                # An explicit project can narrow the pending choices. A different project starts a new search.
                resumed_clarification = True
                words |= pending_words
                if not named:
                    named = pending_projects
                    pending_question = context.pending_question
        if len(named) > 1:
            choices = self._rank(reply_words, named) if resumed_clarification else []
            possible_projects = {topic.parent for topic in choices}
            if len(possible_projects) != 1:
                return self._clarify(decisions, False, pending_question)
            named = possible_projects
        scope = next(iter(named), None)
        # A specific reply can pick one earlier candidate. Use the pending terms
        # when the reply only narrows a project or completes a multiword signal.
        ranked = self._rank(reply_words, named)
        if not ranked and resumed_clarification:
            if scope_only:
                ranked = self._rank(words, named)
            else:
                scope_words = self.projects[scope] if scope else frozenset()
                ranked = self._rank(words, named, required_words=reply_words - pending_words - scope_words)
        if len(ranked) > 1:
            return self._clarify(decisions, scope == project and project is not None, pending_question)
        if not ranked:
            if resumed_clarification and (not reply_projects or scope_only):
                return self._clarify(decisions, scope == project and project is not None, pending_question)
            if scope is None:
                return Result("no_match", bool(project), decisions)
            if scope_only:
                return self._clarify(decisions, project == scope, pending_question)
            path = decisions if project == scope else (scope,)
            selected = scope if path != decisions else None
            return Result("no_results", scope == project, path, selected)

        topic = ranked[0]
        if leaf == topic:
            return Result("ok", True, decisions, documents=(topic.source,))
        if project == topic.parent and leaf is None:
            return Result("ok", True, (*decisions, topic.id), topic.id, (topic.source,))
        return Result("ok", False, (topic.parent,), topic.parent, (topic.source,))

    def topic_for(self, result: Result) -> Topic:
        source, = result.documents
        return self.sources[source.source_id, source.source_version, source.block_id]

    def resolve(self, evidence: Evidence) -> Source:
        return self.sources[evidence.source_id, evidence.source_version, evidence.locator.block_id].source

    def _named_projects(self, words: frozenset[str]) -> set[str]:
        return {key for key, aliases in self.projects.items() if words & aliases}

    def _scope_only(self, query: str, scope: str) -> bool:
        return all(terms(word, self.normalize_korean) & self.projects[scope] for word in terms(query, False))

    def _rank(
        self, words: frozenset[str], scope: set[str], *, required_words: frozenset[str] | None = None,
    ) -> list[Topic]:
        scores = {
            key: max((len(signal) for signal in topic.signals
                      if signal <= words and (required_words is None or signal & required_words)), default=0)
            for key, topic in self.topics.items() if not scope or topic.parent in scope
        }
        highest = max(scores.values(), default=0)
        return [self.topics[key] for key, score in scores.items()
                if score > 0 and highest - score <= self.tie_margin]

    @staticmethod
    def _clarify(decisions: tuple[str, ...], persist: bool, pending_question: str) -> Result:
        return Result("needs_clarification", persist, decisions,
                      clarification_question="어느 프로젝트나 기술을 찾으시는지 더 구체적으로 알려 주세요.",
                      pending_question=pending_question)
