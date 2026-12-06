from __future__ import annotations

import hashlib
import json
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from aims_graph_agent import dataset_loader as loader
from aims_graph_agent.app import create_app
from aims_graph_agent.dataset_loader import REAL_DATASET_ID, REAL_GENERATION
from aims_graph_agent.dataset_loader import snapshot

from .real_format_factory import rehash_pack, write_pack


def test_all_runtime_references_resolve_and_evaluator_keys_never_serialize(authored_real_pack) -> None:
    from aims_graph_agent.dataset_loader import snapshot, resolve_excerpt
    for mode, dataset_id, generation in (
        ("synthetic", "aims-graph-view-poc-v1", "aims-demo-2026-08-18"),
        ("real", REAL_DATASET_ID, REAL_GENERATION),
    ):
        body = snapshot(mode=mode, dataset_id=dataset_id, generation=generation)
        serialized = json.dumps(body)
        for forbidden in ("reference_answer", "forbidden_claims", "expected_", "negative_markers", "required_evidence_refs"):
            assert forbidden not in serialized
        for entity in [*body["graph"]["nodes"], *body["graph"]["edges"]]:
            assert entity["evidence_refs"]
            for ref in entity["evidence_refs"]:
                resolved = resolve_excerpt(mode=mode, dataset_id=dataset_id, generation=generation,
                    source_id=ref["source_id"], excerpt_id=ref["excerpt_id"], version=ref["source_version"])
                assert resolved["source"]["id"] == ref["source_id"]
                assert resolved["excerpt"]["id"] == ref["excerpt_id"]
                if mode == "real":
                    assert resolved["original_url"] == resolved["source"]["url"]
                    assert resolved["source"]["notion_verification"] == "unverified"
        if mode == "synthetic":
            inferred = next(e for e in body["graph"]["edges"] if e["id"] == "rag-opensearch")
            assert inferred["evidence_kind"] == "inferred"
            assert inferred["rationale"] and inferred["limitation"]


def test_tampered_pack_fails_closed_and_nested_refs_are_allowlisted(authored_real_pack) -> None:
    path, raw = authored_real_pack
    def project(data):
        rehash_pack(data)
        write_pack(path, data)
        return loader.snapshot(mode="real", dataset_id=REAL_DATASET_ID, generation=REAL_GENERATION)
    for mutate in (
        lambda p: p["sources"].append(deepcopy(p["sources"][0])),
        lambda p: p["sources"][0]["excerpts"].append(deepcopy(p["sources"][0]["excerpts"][0])),
        lambda p: p["graph"]["edges"][0].update(source="missing"),
        lambda p: p["graph"]["nodes"][0].update(evidence_refs=[]),
        lambda p: p["graph"]["nodes"][0]["evidence_refs"][0].update(excerpt_id="missing"),
        lambda p: p["sources"][0].update(url="https://evil.test/"),
    ):
        altered = deepcopy(raw)
        mutate(altered)
        with pytest.raises(loader.DatasetUnavailable):
            project(altered)
    altered = deepcopy(raw)
    altered["graph"]["nodes"][0]["evidence_refs"][0]["reference_answer"] = "must not cross boundary"
    assert "reference_answer" not in project(altered)["graph"]["nodes"][0]["evidence_refs"][0]


def test_local_snapshot_rejects_remote_host_even_with_local_peer() -> None:
    with TestClient(create_app(local_data_enabled=True)) as client:
        response = client.get("/v1/local/datasets/aims-graph-view-poc-v1/snapshot", params={"generation": "aims-demo-2026-08-18"}, headers={"host": "remote.test"})
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"


def test_local_synthetic_snapshot_is_allowlisted_and_generation_scoped() -> None:
    with TestClient(create_app(local_data_enabled=True)) as client:
        response = client.get(
            "/v1/local/datasets/aims-graph-view-poc-v1/snapshot",
            params={"generation": "aims-demo-2026-08-18", "mode": "synthetic"},
        )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["mode"] == "synthetic"
    assert body["graph"]["nodes"]
    assert "reference_answer" not in body
    assert "forbidden_claims" not in body
    assert all("expected_node_ids" not in node for node in body["graph"]["nodes"])
    assert all(isinstance(ref, dict) for node in body["graph"]["nodes"] for ref in node["evidence_refs"])
    assert all("evidence_kind" in node for node in body["graph"]["nodes"])


def test_exact_synthetic_excerpt_resolution_rejects_wrong_version() -> None:
    digest = snapshot(mode="synthetic", dataset_id="aims-graph-view-poc-v1", generation="aims-demo-2026-08-18")["dataset_sha256"]
    with TestClient(create_app(local_data_enabled=True)) as client:
        good = client.get(
            "/v1/local/datasets/aims-graph-view-poc-v1/sources/fixture:ams-final-report/excerpts/rationale",
            params={"generation": "aims-demo-2026-08-18", "version": "synthetic-v2", "dataset_sha256": digest},
        )
        bad = client.get(
            "/v1/local/datasets/aims-graph-view-poc-v1/sources/fixture:ams-final-report/excerpts/rationale",
            params={"generation": "aims-demo-2026-08-18", "version": "synthetic-v1", "dataset_sha256": digest},
        )
    assert good.status_code == 200
    assert good.json()["excerpt"]["id"] == "rationale"
    assert good.json()["dataset_sha256"] == digest
    assert bad.status_code == 404


def test_excerpt_http_requires_and_checks_dataset_hash() -> None:
    url = "/v1/local/datasets/aims-graph-view-poc-v1/sources/fixture:ams-final-report/excerpts/rationale"
    base = {"generation": "aims-demo-2026-08-18", "version": "synthetic-v2"}
    with TestClient(create_app(local_data_enabled=True)) as client:
        missing = client.get(url, params=base)
        wrong = client.get(url, params={**base, "dataset_sha256": "0" * 64})
    assert missing.status_code == 422
    assert wrong.status_code == 404


def test_raw_hash_is_preserved_and_same_generation_change_is_rejected(authored_real_pack) -> None:
    path, _ = authored_real_pack
    body = loader.snapshot(mode="real", dataset_id=REAL_DATASET_ID, generation=REAL_GENERATION)
    original_bytes = path.read_bytes()
    assert body["dataset_sha256"] == hashlib.sha256(original_bytes).hexdigest()
    # Whitespace leaves canonical integrity/generation valid but changes the
    # exact bytes bound to an already displayed snapshot.
    path.write_bytes(original_bytes + b"\n")
    changed = loader.snapshot(mode="real", dataset_id=REAL_DATASET_ID, generation=REAL_GENERATION)
    assert changed["dataset_sha256"] != body["dataset_sha256"]
    ref = body["graph"]["nodes"][0]["evidence_refs"][0]
    with pytest.raises(loader.DatasetUnavailable):
        loader.resolve_excerpt(mode="real", dataset_id=REAL_DATASET_ID, generation=REAL_GENERATION,
            source_id=ref["source_id"], excerpt_id=ref["excerpt_id"], version=ref["source_version"],
            dataset_sha256=body["dataset_sha256"])


@pytest.mark.parametrize("mutation", ["status", "verification", "integrity"])
def test_real_pack_rejects_approval_or_integrity_tampering(authored_real_pack, mutation) -> None:
    path, tampered = authored_real_pack
    if mutation == "status":
        tampered["sources"][0]["source_status"] = "approved"
        rehash_pack(tampered)
    elif mutation == "verification":
        tampered["sources"][0]["notion_verification"]["state"] = "verified"
        rehash_pack(tampered)
    else:
        tampered["integrity"]["sha256"] = "0" * 64
    write_pack(path, tampered)
    with pytest.raises(loader.DatasetUnavailable):
        loader.snapshot(mode="real", dataset_id=REAL_DATASET_ID, generation=REAL_GENERATION)


def test_real_pack_requires_explicit_mode_and_exact_generation(authored_real_pack) -> None:
    with TestClient(create_app(local_data_enabled=True)) as client:
        response = client.get(
            f"/v1/local/datasets/{REAL_DATASET_ID}/snapshot",
            params={"generation": REAL_GENERATION, "mode": "real"},
        )
        wrong_mode = client.get(
            f"/v1/local/datasets/{REAL_DATASET_ID}/snapshot",
            params={"generation": REAL_GENERATION},
        )
        wrong_generation = client.get(
            f"/v1/local/datasets/{REAL_DATASET_ID}/snapshot",
            params={"generation": "unknown-generation", "mode": "real"},
        )
    assert response.status_code == 200
    assert response.json()["mode"] == "real"
    assert "notion_unverified" in response.json()["limitations"]
    assert wrong_mode.status_code == 404
    assert wrong_generation.status_code == 404


def test_local_dataset_is_opt_in() -> None:
    with TestClient(create_app(local_data_enabled=False)) as client:
        response = client.get(
            "/v1/local/datasets/aims-graph-view-poc-v1/snapshot",
            params={"generation": "aims-demo-2026-08-18"},
        )
    assert response.status_code == 404


def test_synthetic_source_policy_denials_are_neutral_for_revoked_and_unavailable() -> None:
    digest = snapshot(mode="synthetic", dataset_id="aims-graph-view-poc-v1", generation="aims-demo-2026-08-18")["dataset_sha256"]
    with TestClient(create_app(local_data_enabled=True)) as client:
        for policy in ("ams-revoked", "unavailable"):
            response = client.get(
                "/v1/local/datasets/aims-graph-view-poc-v1/sources/fixture:ams-final-report/excerpts/rationale",
                params={"generation": "aims-demo-2026-08-18", "version": "synthetic-v2", "dataset_sha256": digest, "policy": policy},
            )
            assert response.status_code == 403
            assert response.json() == {"detail": {"code": "source_unavailable"}}
            assert response.headers["cache-control"] == "no-store"


def test_remote_origin_cannot_read_local_dataset() -> None:
    with TestClient(create_app(local_data_enabled=True)) as client:
        response = client.get(
            "/v1/local/datasets/aims-graph-view-poc-v1/snapshot",
            params={"generation": "aims-demo-2026-08-18"},
            headers={"Origin": "https://remote.example"},
        )
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("configured,code", [
    (None, "dataset_path_not_configured"),
    ("", "dataset_path_not_configured"),
    ("private-pack.json", "dataset_path_must_be_absolute"),
    ("../datasets/private-pack.json", "dataset_path_must_be_absolute"),
])
def test_real_mode_requires_explicit_absolute_path(monkeypatch, configured, code) -> None:
    if configured is not None:
        monkeypatch.setenv("AIMS_LOCAL_DATASET_PATH", configured)
    with TestClient(create_app(local_data_enabled=True)) as client:
        response = client.get(f"/v1/local/datasets/{REAL_DATASET_ID}/snapshot",
                              params={"generation": REAL_GENERATION, "mode": "real"})
    assert response.status_code == 404
    assert response.json() == {"detail": {"code": code}}
    assert response.headers["cache-control"] == "no-store"
    # Missing private configuration must not disable the standalone fixture.
    assert snapshot(mode="synthetic", dataset_id="aims-graph-view-poc-v1",
                    generation="aims-demo-2026-08-18")["graph"]["nodes"]


def test_missing_absolute_dataset_file_is_neutral(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("AIMS_LOCAL_DATASET_PATH", str(tmp_path / "does-not-exist.json"))
    with TestClient(create_app(local_data_enabled=True)) as client:
        response = client.get(f"/v1/local/datasets/{REAL_DATASET_ID}/snapshot",
                              params={"generation": REAL_GENERATION, "mode": "real"})
    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "dataset_unavailable"}}
    assert str(tmp_path) not in response.text


@pytest.mark.parametrize("path,value", [
    (("sources",), None), (("sources",), {}), (("sources",), [None]),
    (("sources", 0, "notion_verification"), []),
    (("sources", 0, "excerpts"), None), (("sources", 0, "id"), []),
    (("scope",), []), (("graph",), None), (("graph", "nodes"), {}),
    (("graph", "nodes", 0, "evidence_refs"), "not-a-list"),
    (("graph", "nodes", 0, "evidence_refs"), [None]),
    (("graph", "nodes", 0, "evidence_refs", 0, "source_id"), []),
    (("examples",), [None]),
])
def test_malformed_pack_shapes_fail_closed_through_http(authored_real_pack, path, value) -> None:
    filename, pack = authored_real_pack
    target = pack
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    rehash_pack(pack)
    write_pack(filename, pack)
    with TestClient(create_app(local_data_enabled=True)) as client:
        response = client.get(f"/v1/local/datasets/{REAL_DATASET_ID}/snapshot",
                              params={"generation": REAL_GENERATION, "mode": "real"})
    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "dataset_invalid"}}
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("payload", [b"not json", b"\xff", b"[]", b"null"])
def test_invalid_json_input_fails_closed(authored_real_pack, payload) -> None:
    filename, _ = authored_real_pack
    filename.write_bytes(payload)
    with TestClient(create_app(local_data_enabled=True)) as client:
        response = client.get(f"/v1/local/datasets/{REAL_DATASET_ID}/snapshot",
                              params={"generation": REAL_GENERATION, "mode": "real"})
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("provenance", [None, {"nodes": None}, {
    "nodes": [{"id": "fabricated-node-1", "source_id": "fabricated-source-2",
               "passage_id": "excerpt-1", "source_version": "2000-01-01T00:00:00Z",
               "rationale": "forged synthetic provenance"}], "edges": [],
}])
def test_real_refs_cannot_be_overridden_by_synthetic_provenance(authored_real_pack, provenance) -> None:
    filename, pack = authored_real_pack
    before = snapshot(mode="real", dataset_id=REAL_DATASET_ID, generation=REAL_GENERATION)
    pack["provenance"] = provenance
    rehash_pack(pack)
    write_pack(filename, pack)
    after = snapshot(mode="real", dataset_id=REAL_DATASET_ID, generation=REAL_GENERATION)
    assert after["graph"] == before["graph"]
    assert "forged synthetic provenance" not in json.dumps(after)


def test_environment_opt_in_is_exact_and_requires_local_peer(monkeypatch, authored_real_pack) -> None:
    endpoint = f"/v1/local/datasets/{REAL_DATASET_ID}/snapshot"
    params = {"generation": REAL_GENERATION, "mode": "real"}
    for setting, expected in ((None, 404), ("true", 404), ("1", 200)):
        if setting is not None:
            monkeypatch.setenv("AIMS_LOCAL_DATASETS", setting)
        with TestClient(create_app(), client=("127.0.0.1", 45000), base_url="http://localhost") as client:
            response = client.get(endpoint, params=params)
        assert response.status_code == expected
        assert response.headers["cache-control"] == "no-store"
    with TestClient(create_app(), client=("192.0.2.1", 45000), base_url="http://localhost") as client:
        response = client.get(endpoint, params=params)
    assert response.status_code == 404
