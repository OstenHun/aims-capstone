"""Semantic regressions for the production validator using authored inputs."""
from copy import deepcopy

import pytest

from aims_graph_agent.dataset_validation import validate_real_pack

from .real_format_factory import build_real_format_pack, rehash_pack


def test_authored_pack_exercises_full_production_validation() -> None:
    assert validate_real_pack(build_real_format_pack()) == {
        "sources": 3, "excerpts": 6, "nodes": 3, "edges": 1, "examples": 16,
        "project_groups": {"AMDB_AMDC": 1, "ANC_INFRA": 1, "AMS": 1},
        "question_types": {"multi": 10, "insufficient": 5, "single": 1},
    }


@pytest.mark.parametrize("path,value,message", [
    (("synthetic_only",), True, "Real excerpts must not be marked synthetic"),
    (("status",), "approved", "Unexpected dataset scope"),
    (("scope", "runtime_loading"), "automatic", "Runtime scope drift"),
    (("scope", "public_distribution"), True, "Public distribution not authorized"),
    (("scope", "external_model_calls"), True, "Unexpected provider execution"),
    (("scope", "retention_rule"), "", "Retention boundary missing"),
    (("scope", "excludes_aims_documents"), False, "AIMS exclusion missing"),
    (("scope", "notion_mutation"), True, "Unexpected source mutation"),
    (("scope", "evaluation_boundary"), "", "Evaluation boundary missing"),
    (("sources", 0, "url"), "https://evil.invalid/", "Unexpected source host"),
    (("sources", 0, "url"), "https://app.notion.com/p/wrong", "Source ID/URL mismatch"),
    (("sources", 0, "source_status"), "approved", "Approval must not be inferred"),
    (("sources", 0, "notion_verification", "state"), "verified", "Approval must not be inferred"),
    (("sources", 0, "source_acl"), "public", "ACL must not be fabricated"),
    (("sources", 0, "source_sensitivity"), "public", "Sensitivity must not be fabricated"),
    (("sources", 0, "page_last_edited_at"), "", "Source dates missing"),
    (("sources", 0, "captured_at"), "", "Source dates missing"),
    (("sources", 0, "selected_content_sha256"), "0" * 64, "Selected-content hash mismatch"),
    (("sources", 0, "excerpts", 0, "sha256"), "0" * 64, "Excerpt hash mismatch"),
    (("sources", 0, "excerpts", 0, "source_block_id"), "invented", "Block locator must not be invented"),
    (("sources", 0, "excerpts", 0, "locator_kind"), "native_block", "Unexpected locator"),
    (("sources", 0, "excerpts", 0, "heading"), "", "Empty evidence locator"),
    (("sources", 0, "excerpts", 0, "source_match_verified"), False, "Source matching not recorded"),
    (("sources", 0, "title"), "AIMS test source", "AIMS source included"),
    (("sources", 0, "path"), "AIMS/test", "AIMS source included"),
    (("sources", 0, "native_project"), "AIMS", "AIMS source included"),
    (("sources", 0, "project_group"), "OTHER", "Project coverage changed"),
    (("sources", 0, "project_membership_basis"), "guessed", "Unverified project grouping"),
    (("graph", "nodes", 0, "evidence_refs"), [], "Missing evidence"),
    (("graph", "nodes", 0, "evidence_refs", 0, "excerpt_id"), "missing", "Dangling evidence reference"),
    (("graph", "nodes", 0, "claim_status"), "established_fact", "Claim promoted to established operational fact"),
    (("graph", "edges", 0, "source"), "missing", "Dangling graph endpoint"),
    (("graph", "edges", 0, "target"), "missing", "Dangling graph endpoint"),
    (("examples", 0, "expected_source_ids"), [], "Expected citation set mismatch"),
    (("examples", 0, "expected_node_ids"), ["missing"], "Unknown expected node"),
    (("examples", 0, "expected_edge_ids"), ["missing"], "Unknown expected edge"),
    (("examples", 0, "expected_node_ids"), ["fabricated-node-1"], "Example path is not closed"),
    (("examples", 0, "execution_status"), "passed", "App results must be recorded separately"),
    (("examples", 0, "reference_answer"), "", "Answer criteria missing"),
    (("examples", 0, "forbidden_claims"), [], "Answer criteria missing"),
    (("examples", 0, "question_type"), "unknown", "Unknown question type"),
    (("examples", 0, "question_type"), "single", "Single-source question crosses sources"),
    (("examples", 15, "question_type"), "multi", "Multi-source question has one source"),
    (("examples", 0, "answerability"), "insufficient_evidence", "Answerability mismatch"),
])
def test_semantic_rules_survive_valid_outer_hash(path, value, message) -> None:
    pack = build_real_format_pack()
    target = pack
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    rehash_pack(pack)
    with pytest.raises(ValueError, match=message):
        validate_real_pack(pack)


@pytest.mark.parametrize("mutation,message", [
    ("duplicate_source", "Duplicate ID"),
    ("duplicate_excerpt", "Duplicate ID"),
    ("duplicate_node", "Duplicate ID"),
    ("duplicate_edge", "Duplicate ID"),
    ("duplicate_example", "Duplicate ID"),
    ("duplicate_page", "Duplicate source page"),
    ("exact_edge_evidence", "Question omits exact edge evidence"),
    ("edge_source_citation", "Example omits edge citation"),
    ("unused_source", "Source unused by questions"),
    ("multi_diversity", "Evaluation diversity lost"),
    ("insufficient_diversity", "Evaluation diversity lost"),
    ("no_abstention", "Missing abstention example"),
    ("graph_id_overlap", "Graph IDs overlap"),
])
def test_collection_rules_survive_valid_outer_hash(mutation, message) -> None:
    pack = build_real_format_pack()
    collections = {
        "duplicate_source": pack["sources"], "duplicate_excerpt": pack["sources"][0]["excerpts"],
        "duplicate_node": pack["graph"]["nodes"], "duplicate_edge": pack["graph"]["edges"],
        "duplicate_example": pack["examples"],
    }
    if mutation in collections:
        items = collections[mutation]
        items.append(deepcopy(items[0]))
    elif mutation == "duplicate_page":
        pack["sources"][1].update(page_id=pack["sources"][0]["page_id"], url=pack["sources"][0]["url"])
    elif mutation == "exact_edge_evidence":
        pack["examples"][0]["required_evidence_refs"][0]["excerpt_id"] = "excerpt-1"
    elif mutation == "edge_source_citation":
        pack["examples"][0]["required_evidence_refs"].pop(0)
        pack["examples"][0]["expected_source_ids"].pop(0)
    elif mutation == "unused_source":
        for example in pack["examples"][:10]:
            example["required_evidence_refs"].pop()
            example["expected_source_ids"].pop()
    elif mutation == "multi_diversity":
        pack["examples"].pop(0)
    elif mutation == "insufficient_diversity":
        pack["examples"].pop(10)
    elif mutation == "no_abstention":
        pack["examples"] = [e for e in pack["examples"] if e["question_type"] != "insufficient"]
    elif mutation == "graph_id_overlap":
        pack["graph"]["edges"][0]["id"] = "fabricated-node-1"
        for example in pack["examples"][:10]:
            example["expected_edge_ids"] = ["fabricated-node-1"]
    rehash_pack(pack)
    with pytest.raises(ValueError, match=message):
        validate_real_pack(pack)


@pytest.mark.parametrize("text", [
    "https://app.notion.com/p/fabricated", "file://fabricated", "```example```",
    "<mention fabricated>", "<embed fabricated>", "<file fabricated>", "192.0.2.1", "nobody@example.invalid",
])
def test_excluded_passage_patterns_with_all_hashes_recomputed(text) -> None:
    pack = build_real_format_pack()
    pack["sources"][0]["excerpts"][0]["text"] = text
    rehash_pack(pack, content=True)
    with pytest.raises(ValueError, match="Excluded excerpt content"):
        validate_real_pack(pack)


@pytest.mark.parametrize("metadata", ["X-Amz-invented", "user://invented", "prod-files-secure", "https://example.invalid/"])
def test_excluded_metadata_patterns_with_recomputed_hash(metadata) -> None:
    pack = build_real_format_pack()
    pack["extra_metadata"] = metadata
    rehash_pack(pack)
    with pytest.raises(ValueError, match="Excluded source metadata or URL found"):
        validate_real_pack(pack)
