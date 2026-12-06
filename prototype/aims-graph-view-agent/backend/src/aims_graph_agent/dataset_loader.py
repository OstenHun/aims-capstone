"""Local-only, allowlisted projections of the PoC data packs.

This module intentionally keeps evaluator material out of the runtime shape.
It is a file-backed local PoC boundary, not a retrieval or authorization layer.
"""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
from typing import Any, Literal

from .dataset_validation import validate_real_pack

FIXTURE_PATH = Path(__file__).resolve().parents[3] / "fixtures" / "graph-view-poc-v1.json"
REAL_DATASET_ID = "amdb-infra-notion-v1"
REAL_GENERATION = "amdb-infra-2026-09-15-v1"

Mode = Literal["synthetic", "real"]


class DatasetUnavailable(ValueError):
    """Raised when an opted-in local pack cannot be used safely."""


def _load(path: Path) -> tuple[dict[str, Any], str]:
    try:
        data = path.read_bytes()
        value = json.loads(data)
    except (OSError, ValueError, RecursionError) as exc:
        raise DatasetUnavailable("dataset_unavailable") from exc
    if not isinstance(value, dict):
        raise DatasetUnavailable("dataset_invalid")
    return value, hashlib.sha256(data).hexdigest()


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _synthetic() -> tuple[dict[str, Any], str, str, str]:
    raw, digest = _load(FIXTURE_PATH)
    dataset = _text(raw.get("dataset_id"))
    generation = _text(raw.get("graph_generation"))
    if not dataset or not generation or raw.get("synthetic_only") is not True:
        raise DatasetUnavailable("dataset_invalid")
    return raw, dataset, generation, digest


def _real_path() -> Path:
    # Resolve only an operator-supplied absolute file path, never a hub default.
    configured = os.getenv("AIMS_LOCAL_DATASET_PATH")
    if not configured:
        raise DatasetUnavailable("dataset_path_not_configured")
    path = Path(configured)
    if not path.is_absolute():
        raise DatasetUnavailable("dataset_path_must_be_absolute")
    return path


def _real() -> tuple[dict[str, Any], str, str, str]:
    raw, digest = _load(_real_path())
    dataset, generation = _text(raw.get("dataset_id")), _text(raw.get("graph_generation"))
    if dataset != REAL_DATASET_ID or generation != REAL_GENERATION:
        raise DatasetUnavailable("dataset_generation_mismatch")
    try:
        validate_real_pack(raw)
    except (ValueError, RecursionError) as exc:
        raise DatasetUnavailable("dataset_invalid") from exc
    return raw, dataset, generation, digest


def _source_projection(source: dict[str, Any], *, real: bool) -> dict[str, Any]:
    if real:
        excerpts = [
            {
                "id": e.get("id"),
                "heading": e.get("heading"),
                "section_context": e.get("section_context"),
                "text": e.get("text"),
                "format": e.get("format"),
            }
            for e in source.get("excerpts", [])
            if isinstance(e, dict) and isinstance(e.get("id"), str) and isinstance(e.get("text"), str)
        ]
        url = source.get("url") if isinstance(source.get("url"), str) else None
        if not (isinstance(url, str) and (url.startswith("https://www.notion.so/") or url.startswith("https://app.notion.com/"))):
            raise DatasetUnavailable("dataset_invalid")
        return {
            "id": source.get("id"), "title": source.get("title"), "url": url,
            "version": source.get("page_last_edited_at") or source.get("captured_at"),
            "status": source.get("source_status", "unverified"),
            "notion_verification": source.get("notion_verification", {}).get("state", "unverified") if isinstance(source.get("notion_verification"), dict) else "unverified",
            "captured_at": source.get("captured_at"), "page_last_edited_at": source.get("page_last_edited_at"),
            "connector_body_as_of": source.get("connector_body_as_of"),
            "excerpts": excerpts,
        }
    passages = source.get("passages", [])
    url = source.get("url") if isinstance(source.get("url"), str) else None
    if url is None or not url.startswith("https://example.invalid/"):
        raise DatasetUnavailable("dataset_invalid")
    excerpts = [{"id": p.get("id"), "text": p.get("text")} for p in passages if isinstance(p, dict)]
    return {"id": source.get("id"), "title": source.get("title"), "url": url,
            "version": source.get("version"), "status": source.get("status"), "excerpts": excerpts}


def snapshot(*, mode: Mode, dataset_id: str | None = None, generation: str | None = None) -> dict[str, Any]:
    raw, expected_dataset, expected_generation, digest = _real() if mode == "real" else _synthetic()
    if dataset_id != expected_dataset or generation != expected_generation:
        raise DatasetUnavailable("dataset_generation_mismatch")
    graph = raw.get("graph")
    if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list) or not isinstance(graph.get("edges"), list):
        raise DatasetUnavailable("dataset_invalid")
    nodes = []
    for node in graph["nodes"]:
        if isinstance(node, dict) and isinstance(node.get("id"), str):
            nodes.append({k: node[k] for k in ("id", "label", "kind", "summary", "x", "y", "evidence_refs", "claim_status", "evidence_kind", "rationale", "limitation") if k in node})
    edges = []
    for edge in graph["edges"]:
        if isinstance(edge, dict) and all(isinstance(edge.get(k), str) for k in ("id", "source", "target", "type")):
            edges.append({k: edge[k] for k in ("id", "source", "target", "type", "label", "evidence_refs", "claim_status", "evidence_kind", "rationale", "limitation") if k in edge})
    node_ids = [n["id"] for n in nodes]
    edge_ids = [e["id"] for e in edges]
    if len(nodes) != len(graph["nodes"]) or len(edges) != len(graph["edges"]) or set(node_ids) & set(edge_ids):
        raise DatasetUnavailable("dataset_invalid")
    if len(node_ids) != len(set(node_ids)) or len(edge_ids) != len(set(edge_ids)):
        raise DatasetUnavailable("dataset_invalid")
    if any(e["source"] not in node_ids or e["target"] not in node_ids for e in edges):
        raise DatasetUnavailable("dataset_invalid")
    sources = [_source_projection(s, real=mode == "real") for s in raw.get("sources", []) if isinstance(s, dict)]
    # Real packs use the validated evidence_refs format. Synthetic provenance is
    # a separate fixture format and must never override those real references.
    provenance = raw.get("provenance", {}) if mode == "synthetic" else {}
    provenance_maps = {kind: {item.get("id"): item for item in provenance.get(kind, []) if isinstance(item, dict)} for kind in ("nodes", "edges")}
    source_map = {s["id"]: s for s in sources if isinstance(s.get("id"), str)}
    if len(source_map) != len(sources):
        raise DatasetUnavailable("dataset_invalid")
    for source in sources:
        excerpts = source["excerpts"]
        if len({e["id"] for e in excerpts}) != len(excerpts):
            raise DatasetUnavailable("dataset_invalid")
    for kind, entities in (("nodes", nodes), ("edges", edges)):
        for entity in entities:
            info = provenance_maps[kind].get(entity["id"])
            if info:
                source = source_map.get(info.get("source_id"))
                passage = next((p for p in source.get("excerpts", []) if p.get("id") == info.get("passage_id")), None) if source else None
                if not source or not passage or info.get("source_version") != source.get("version"):
                    raise DatasetUnavailable("dataset_invalid")
                ref = {"source_id": info["source_id"], "excerpt_id": info["passage_id"], "source_version": info["source_version"], "evidence_kind": info.get("evidence_kind")}
                for key in ("rationale", "limitation"):
                    if key in info:
                        ref[key] = info[key]
                entity["evidence_refs"] = [ref]
                entity["evidence_kind"] = info.get("evidence_kind")
                for key in ("rationale", "limitation"):
                    if key in info:
                        entity[key] = info[key]
            elif mode == "real":
                if not entity.get("evidence_refs"):
                    raise DatasetUnavailable("dataset_invalid")
                refs = []
                for old in entity["evidence_refs"]:
                    source = source_map.get(old.get("source_id")) if isinstance(old, dict) else None
                    if not source or not any(p.get("id") == old.get("excerpt_id") for p in source.get("excerpts", [])):
                        raise DatasetUnavailable("dataset_invalid")
                    refs.append({"source_id": old["source_id"], "excerpt_id": old["excerpt_id"], "source_version": source.get("version")})
                entity["evidence_refs"] = refs
            else:
                raise DatasetUnavailable("dataset_invalid")
    limitations = (["synthetic_test_only", "no_external_navigation"] if mode == "synthetic" else
                   ["notion_unverified", "historical_capture", "qa_scope_only", "no_external_navigation"])
    return {"dataset_id": expected_dataset, "generation": expected_generation, "mode": mode, "dataset_sha256": digest,
            "graph": {"nodes": nodes, "edges": edges}, "sources": sources, "limitations": limitations}


def resolve_excerpt(*, mode: Mode, dataset_id: str, generation: str, source_id: str, excerpt_id: str, version: str, dataset_sha256: str | None = None, policy: str = "ams-visible") -> dict[str, Any]:
    if mode == "synthetic" and policy != "ams-visible":
        raise PermissionError("source_unavailable")
    result = snapshot(mode=mode, dataset_id=dataset_id, generation=generation)
    if dataset_sha256 is not None and result["dataset_sha256"] != dataset_sha256:
        raise DatasetUnavailable("dataset_generation_mismatch")
    for source in result["sources"]:
        if source["id"] == source_id and source.get("version") == version:
            for excerpt in source["excerpts"]:
                if excerpt["id"] == excerpt_id:
                    return {"dataset_id": dataset_id, "generation": generation, "mode": mode, "dataset_sha256": result["dataset_sha256"],
                            "source": {k: source[k] for k in ("id", "title", "url", "version", "status", "notion_verification", "captured_at", "page_last_edited_at", "connector_body_as_of") if k in source},
                            "excerpt": excerpt, "original_url": (f"{source['url']}?version={version}#{excerpt_id}" if mode == "synthetic" else source["url"]), "limitations": result["limitations"]}
    raise DatasetUnavailable("source_reference_not_found")
