"""Authored synthetic data for the real-pack schema; never copied source data.

``synthetic_only=False`` and ``source_match_verified=True`` are required by that
schema. Here they are fabricated test inputs, not authenticity or approval
claims. The UUIDs, dates, passages, and evaluation answers below are invented.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from uuid import UUID

from aims_graph_agent.dataset_loader import REAL_DATASET_ID, REAL_GENERATION


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def rehash_pack(pack: dict, *, content: bool = False) -> None:
    """Recompute hashes independently of the production validator."""
    if content:
        for source in pack["sources"]:
            for excerpt in source["excerpts"]:
                excerpt["sha256"] = _digest(excerpt["text"])
            selected = [{"id": e["id"], "text": e["text"]} for e in source["excerpts"]]
            source["selected_content_sha256"] = _digest(_canonical(selected))
    pack["integrity"] = {"sha256": _digest(_canonical({k: v for k, v in pack.items() if k != "integrity"}))}


def write_pack(path: Path, pack: dict) -> None:
    path.write_text(json.dumps(pack, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_real_format_pack() -> dict:
    sources = []
    for number, group in enumerate(("AMDB_AMDC", "ANC_INFRA", "AMS"), start=1):
        page_id = UUID(int=number).hex
        sources.append({
            "id": f"fabricated-source-{number}",
            "title": f"Authored test source {number}",
            "path": f"Test fixtures/source-{number}",
            "native_project": f"Fabricated project {number}",
            "page_id": page_id,
            "url": f"https://app.notion.com/p/{page_id}",
            "project_group": group,
            "project_membership_basis": "native_parent_path",
            "source_status": "approval_not_provided",
            "source_acl": "not_exposed_by_connector",
            "source_sensitivity": "unknown",
            "notion_verification": {"state": "unverified"},
            "page_last_edited_at": "2000-01-01T00:00:00Z",
            "captured_at": "2000-01-02T00:00:00Z",
            "connector_body_as_of": "2000-01-01T00:00:00Z",
            "excerpts": [{
                "id": f"excerpt-{excerpt_number}",
                "heading": f"Invented heading {excerpt_number}",
                "section_context": "Authored solely for a software test",
                "text": f"Synthetic test passage {number}.{excerpt_number}; no source document was used.",
                "format": "plain_text",
                "source_block_id": None,
                "locator_kind": "heading_and_exact_quote",
                "source_match_verified": True,
            } for excerpt_number in (1, 2)],
        })

    def ref(number: int, excerpt: int = 1) -> dict:
        return {"source_id": f"fabricated-source-{number}", "excerpt_id": f"excerpt-{excerpt}"}

    nodes = [{
        "id": f"fabricated-node-{number}", "label": f"Test node {number}",
        "kind": "concept", "summary": "Invented node for validation",
        "claim_status": "source_description", "evidence_refs": [ref(number)],
    } for number in (1, 2, 3)]
    # The first edge deliberately cites a different excerpt in source 1, so a
    # source-only check cannot satisfy the exact-edge-evidence regression test.
    edges = [{
        "id": "fabricated-edge-1", "source": nodes[0]["id"], "target": nodes[1]["id"],
        "type": "relates_to", "label": "Invented relation",
        "claim_status": "proposal", "evidence_refs": [ref(1, 2)],
    }]
    examples = []
    for number in range(10):
        examples.append({
            "id": f"fabricated-multi-{number}", "question_type": "multi",
            "answerability": "answerable", "required_evidence_refs": [ref(1, 2), ref(2), ref(3)],
            "expected_source_ids": [s["id"] for s in sources],
            "expected_node_ids": [n["id"] for n in nodes],
            "expected_edge_ids": [edges[0]["id"]],
        })
    for number in range(5):
        examples.append({
            "id": f"fabricated-insufficient-{number}", "question_type": "insufficient",
            "answerability": "insufficient_evidence", "required_evidence_refs": [ref(1)],
            "expected_source_ids": [sources[0]["id"]],
            "expected_node_ids": [], "expected_edge_ids": [],
        })
    examples.append({
        "id": "fabricated-single", "question_type": "single", "answerability": "answerable",
        "required_evidence_refs": [ref(1)], "expected_source_ids": [sources[0]["id"]],
        "expected_node_ids": [nodes[0]["id"]], "expected_edge_ids": [],
    })
    for example in examples:
        example.update(execution_status="prepared_not_run", reference_answer="Fabricated evaluator answer",
                       forbidden_claims=["Fabricated forbidden claim"])
    pack = {
        "dataset_id": REAL_DATASET_ID, "graph_generation": REAL_GENERATION,
        "synthetic_only": False, "status": "local_reference_examples",
        "test_data_notice": "Entirely authored synthetic data exercising the real-pack schema",
        "scope": {
            "runtime_loading": "manual_only_not_connected", "public_distribution": False,
            "external_model_calls": False, "retention_rule": "Ephemeral software test input",
            "excludes_aims_documents": True, "notion_mutation": False,
            "evaluation_boundary": "Fabricated answers evaluate only test behavior",
        },
        "sources": sources, "graph": {"nodes": nodes, "edges": edges}, "examples": examples,
    }
    rehash_pack(pack, content=True)
    return pack
