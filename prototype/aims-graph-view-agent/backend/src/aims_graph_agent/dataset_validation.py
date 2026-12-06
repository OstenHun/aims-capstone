"""Offline validation of the supported local reference-pack format.

These are content-free rules extracted from the two original pack validators.
Validation never fetches source URLs, reads another pack, or prints passages.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from urllib.parse import urlparse
from uuid import UUID


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def indexed(items: list[dict]) -> dict[str, dict]:
    require(isinstance(items, list), "Expected an item list")
    require(all(isinstance(item, dict) and isinstance(item.get("id"), str)
                and bool(item["id"]) for item in items), "Invalid item ID")
    result = {item["id"]: item for item in items}
    require(len(result) == len(items), "Duplicate ID")
    return result


def _validate_reference_pack(pack: dict) -> dict[str, int]:
    require(pack["synthetic_only"] is False, "Real excerpts must not be marked synthetic")
    require(pack["status"] == "local_reference_examples", "Unexpected dataset scope")
    require(pack["scope"]["runtime_loading"] == "manual_only_not_connected", "Runtime scope drift")
    require(pack["scope"]["public_distribution"] is False, "Public distribution not authorized")
    require(pack["scope"]["external_model_calls"] is False, "Unexpected provider execution")
    require(bool(pack["scope"]["retention_rule"]), "Retention boundary missing")
    sources = indexed(pack["sources"])
    nodes = indexed(pack["graph"]["nodes"])
    edges = indexed(pack["graph"]["edges"])
    examples = indexed(pack["examples"])
    evidence = set()
    excerpt_count = 0
    for source in sources.values():
        url = urlparse(source["url"])
        page_id = UUID(source["page_id"]).hex
        require(url.scheme == "https" and url.netloc == "app.notion.com", "Unexpected source host")
        require(url.path == f"/p/{page_id}" and not url.query and not url.fragment, "Source ID/URL mismatch")
        require(source["notion_verification"]["state"] == "unverified", "Approval must not be inferred")
        require(source["source_acl"] == "not_exposed_by_connector", "ACL must not be fabricated")
        require(source["source_sensitivity"] == "unknown", "Sensitivity must not be fabricated")
        require(bool(source["page_last_edited_at"] and source["captured_at"]), "Source dates missing")
        excerpts = indexed(source["excerpts"])
        excerpt_count += len(excerpts)
        for excerpt in excerpts.values():
            require(excerpt["sha256"] == digest(excerpt["text"]), "Excerpt hash mismatch")
            require(excerpt["source_block_id"] is None, "Block locator must not be invented")
            require(excerpt["locator_kind"] == "heading_and_exact_quote", "Unexpected locator")
            require(bool(excerpt["heading"] and excerpt["text"]), "Empty evidence locator")
            require(excerpt["source_match_verified"] is True, "Source matching not recorded")
            evidence.add((source["id"], excerpt["id"]))
        selected = [{"id": e["id"], "text": e["text"]} for e in source["excerpts"]]
        require(source["selected_content_sha256"] == digest(canonical(selected)), "Selected-content hash mismatch")

    def check_refs(refs: list[dict]) -> set[str]:
        require(isinstance(refs, list) and bool(refs), "Missing evidence")
        require(all(isinstance(ref, dict) for ref in refs), "Invalid evidence reference")
        for ref in refs:
            require((ref["source_id"], ref["excerpt_id"]) in evidence, "Dangling evidence reference")
        return {ref["source_id"] for ref in refs}

    for item in [*nodes.values(), *edges.values()]:
        check_refs(item["evidence_refs"])
        require(item["claim_status"] in {
            "source_description", "author_opinion", "proposal", "historical_source", "historical_proposal",
        }, "Claim promoted to established operational fact")
    for edge in edges.values():
        require(edge["source"] in nodes and edge["target"] in nodes, "Dangling graph endpoint")
    for example in examples.values():
        used_sources = check_refs(example["required_evidence_refs"])
        require(used_sources == set(example["expected_source_ids"]), "Expected citation set mismatch")
        require(set(example["expected_node_ids"]) <= nodes.keys(), "Unknown expected node")
        require(set(example["expected_edge_ids"]) <= edges.keys(), "Unknown expected edge")
        for edge_id in example["expected_edge_ids"]:
            edge = edges[edge_id]
            require({edge["source"], edge["target"]} <= set(example["expected_node_ids"]), "Example path is not closed")
            require(check_refs(edge["evidence_refs"]) <= used_sources, "Example omits edge citation")
        require(example["execution_status"] == "prepared_not_run", "App results must be recorded separately")
        require(bool(example["reference_answer"] and example["forbidden_claims"]), "Answer criteria missing")
    require(any(e["answerability"] == "insufficient_evidence" for e in examples.values()), "Missing abstention example")
    raw = canonical(pack)
    for pattern in (r"X-Amz-", r"user://", r"prod-files-secure", r"https?://(?!app\.notion\.com/)"):
        require(re.search(pattern, raw, re.IGNORECASE) is None, "Excluded source metadata or URL found")
    expected = pack["integrity"]["sha256"]
    body = {key: value for key, value in pack.items() if key != "integrity"}
    require(expected == digest(canonical(body)), "Dataset hash mismatch")
    return {"sources": len(sources), "excerpts": excerpt_count, "nodes": len(nodes), "edges": len(edges), "examples": len(examples)}


def _validate_corpus(pack: dict) -> dict:
    counts = _validate_reference_pack(pack)
    require(pack["scope"]["excludes_aims_documents"] is True, "AIMS exclusion missing")
    require(pack["scope"]["notion_mutation"] is False, "Unexpected source mutation")
    require(bool(pack["scope"]["evaluation_boundary"]), "Evaluation boundary missing")
    sources = {s["id"]: s for s in pack["sources"]}
    require(len({s["page_id"] for s in sources.values()}) == len(sources), "Duplicate source page")
    groups = Counter(s["project_group"] for s in sources.values())
    require(set(groups) == {"AMDB_AMDC", "ANC_INFRA", "AMS"}, "Project coverage changed")
    for source in sources.values():
        metadata = " ".join(str(source.get(k, "")) for k in ("title", "path", "native_project"))
        require(re.search(r"\bAIMS\b", metadata, re.I) is None, "AIMS source included")
        require(source["project_membership_basis"] in {"native_parent_path", "native_project_property"}, "Unverified project grouping")
        for excerpt in source["excerpts"]:
            text = excerpt["text"]
            require(re.search(r"https?://|file://|```|<mention|<embed|<file|\b\d{1,3}(?:\.\d{1,3}){3}\b|[\w.+-]+@[\w.-]+\.[a-z]{2,}", text, re.I) is None, "Excluded excerpt content")
    edges = {e["id"]: e for e in pack["graph"]["edges"]}
    seen = set()
    kinds = Counter()
    for example in pack["examples"]:
        refs = {(r["source_id"], r["excerpt_id"]) for r in example["required_evidence_refs"]}
        source_ids = {r[0] for r in refs}
        seen |= source_ids
        kinds[example["question_type"]] += 1
        require(example["question_type"] in {"single", "multi", "insufficient"}, "Unknown question type")
        if example["question_type"] == "single":
            require(len(source_ids) == 1, "Single-source question crosses sources")
        if example["question_type"] == "multi":
            require(len(source_ids) >= 2, "Multi-source question has one source")
        require((example["question_type"] == "insufficient") == (example["answerability"] == "insufficient_evidence"), "Answerability mismatch")
        for edge_id in example["expected_edge_ids"]:
            edge_refs = {(r["source_id"], r["excerpt_id"]) for r in edges[edge_id]["evidence_refs"]}
            require(edge_refs <= refs, "Question omits exact edge evidence")
    require(seen == sources.keys(), "Source unused by questions")
    require(kinds["multi"] >= 10 and kinds["insufficient"] >= 5, "Evaluation diversity lost")
    counts.update(project_groups=dict(groups), question_types=dict(kinds))
    return counts

def validate_real_pack(pack: dict) -> dict:
    """Validate structure, trust, scope, provenance, diversity, and integrity.

    The format's ``synthetic_only=False`` describes the local reference schema.
    Unit tests deliberately author synthetic content in this format; this flag
    and the validator's success do not prove source authenticity or approval.
    Rule failures use fixed text; the HTTP loader exposes only sanitized codes.
    """
    try:
        require(isinstance(pack, dict), "Expected a dataset object")
        counts = _validate_corpus(pack)
        for source in pack["sources"]:
            require(source.get("source_status") == "approval_not_provided",
                    "Approval must not be inferred")
        require(not (set(item["id"] for item in pack["graph"]["nodes"])
                     & set(item["id"] for item in pack["graph"]["edges"])),
                "Graph IDs overlap")
        return counts
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("Malformed dataset structure") from exc
