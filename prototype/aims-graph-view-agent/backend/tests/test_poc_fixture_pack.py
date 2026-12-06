"""Validate the synthetic AIMS-14 Graph View PoC fixture pack."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlparse

import pytest
from pydantic import ValidationError

from aims_graph_agent.graph_catalog import (
    ACTIVE_GRAPH_GENERATION,
    THANOS_EDGE_IDS,
    THANOS_NODE_IDS,
    DEFAULT_GRAPH_CATALOG,
)
from aims_graph_agent.schemas import GraphCommandPayload, RunRequest


FIXTURE_PATH = (
    Path(__file__).resolve().parents[2]
    / "fixtures"
    / "graph-view-poc-v1.json"
)


def _load_fixture() -> dict[str, object]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _ids(items: list[dict[str, object]]) -> list[str]:
    return [str(item["id"]) for item in items]


def test_fixture_is_synthetic_and_uses_reserved_urls() -> None:
    fixture = _load_fixture()
    assert fixture["status"] == "candidate"
    assert fixture["synthetic_only"] is True
    assert fixture["graph_generation"] == ACTIVE_GRAPH_GENERATION

    sources = fixture["sources"]
    assert isinstance(sources, list)
    for source in sources:
        assert isinstance(source, dict)
        parsed = urlparse(str(source["url"]))
        assert parsed.scheme == "https"
        assert parsed.hostname == "example.invalid"
        assert source["sensitivity"] == "synthetic"


def test_graph_ids_and_endpoints_are_unique_and_closed() -> None:
    fixture = _load_fixture()
    graph = fixture["graph"]
    assert isinstance(graph, dict)
    nodes = graph["nodes"]
    edges = graph["edges"]
    assert isinstance(nodes, list)
    assert isinstance(edges, list)

    node_ids = _ids(nodes)
    edge_ids = _ids(edges)
    assert len(node_ids) == len(set(node_ids))
    assert len(edge_ids) == len(set(edge_ids))

    known_nodes = set(node_ids)
    for edge in edges:
        assert isinstance(edge, dict)
        assert edge["source"] in known_nodes
        assert edge["target"] in known_nodes


def test_scenarios_cover_all_srs_acceptance_ids_and_known_references() -> None:
    fixture = _load_fixture()
    graph = fixture["graph"]
    scenarios = fixture["scenarios"]
    sources = fixture["sources"]
    assert isinstance(graph, dict)
    assert isinstance(scenarios, list)
    assert isinstance(sources, list)

    expected_scenario_ids = {f"SRS-AC-{number:02d}" for number in range(1, 19)}
    scenario_ids = set(_ids(scenarios))
    assert scenario_ids == expected_scenario_ids

    known_nodes = set(_ids(graph["nodes"]))
    known_edges = set(_ids(graph["edges"]))
    known_sources = set(_ids(sources))
    for scenario in scenarios:
        assert isinstance(scenario, dict)
        assert scenario["readiness"] in {
            "automatable_now",
            "manual_now",
            "blocked",
        }
        assert str(scenario["owner_work_item"]).startswith("AIMS-")
        assert set(scenario["expected_node_ids"]).issubset(known_nodes)
        assert set(scenario["expected_edge_ids"]).issubset(known_edges)
        assert set(scenario["expected_source_ids"]).issubset(known_sources)
        assert scenario["assertions"]
        if scenario["readiness"] == "blocked":
            assert scenario.get("blocked_by")


def test_existing_thanos_vertical_slice_matches_ac03() -> None:
    fixture = _load_fixture()
    scenarios = fixture["scenarios"]
    assert isinstance(scenarios, list)
    scenario = next(item for item in scenarios if item["id"] == "SRS-AC-03")

    assert set(scenario["expected_node_ids"]) == THANOS_NODE_IDS
    assert set(scenario["expected_edge_ids"]) == THANOS_EDGE_IDS
    assert scenario["expected_source_ids"] == ["fixture:ams-final-report"]


def _validate_preparation(fixture: dict) -> None:
    """Check fixture integrity, not application behavior or production security."""
    for items in (fixture["sources"], fixture["scenarios"], fixture["policy_profiles"],
                  fixture["state_profiles"], fixture["run_profiles"], fixture["attack_cases"]):
        assert len(_ids(items)) == len(set(_ids(items))), "duplicate ID"
    sources = {item["id"]: item for item in fixture["sources"]}
    nodes = {item["id"]: item for item in fixture["graph"]["nodes"]}
    edges = {item["id"]: item for item in fixture["graph"]["edges"]}
    policies = {item["id"]: item for item in fixture["policy_profiles"]}
    states = {item["id"]: item for item in fixture["state_profiles"]}
    scenarios = {item["id"]: item for item in fixture["scenarios"]}
    assert set(scenarios) == {f"SRS-AC-{n:02d}" for n in range(1, 19)}
    for source in sources.values():
        assert source["policy_scope"] == "simulated_approval_only"
        assert source["applicability"] == "synthetic_test_only"
        passage_ids = _ids(source["passages"])
        assert passage_ids and len(passage_ids) == len(set(passage_ids))
        assert all(passage["text"].strip() for passage in source["passages"])
        parsed = urlparse(source["url"])
        assert parsed.scheme == "https" and parsed.netloc == "example.invalid"

    for kind, items in (("nodes", nodes), ("edges", edges)):
        refs = fixture["provenance"][kind]
        assert len(refs) == len(items) and set(_ids(refs)) == set(items), "provenance coverage"
        for ref in refs:
            source = sources[ref["source_id"]]
            assert ref["source_version"] == source["version"], "evidence version"
            assert ref["passage_id"] in _ids(source["passages"]), "evidence passage"
            assert ref["evidence_kind"] in {"explicit", "inferred"}
            if ref["evidence_kind"] == "inferred":
                assert ref.get("rationale") and ref.get("limitation"), "inference limits"
    assert any(ref["evidence_kind"] == "inferred" for ref in fixture["provenance"]["edges"])
    for policy in policies.values():
        assert set(policy["source_ids"]) <= sources.keys()
        if policy["decision"] == "unavailable":
            assert not policy["source_ids"]
    for state in states.values():
        assert state["policy_id"] in policies
        assert state["graph_generation"] == fixture["graph_generation"]
        assert set(state["visible_node_ids"]) <= nodes.keys()
        assert set(state["visible_edge_ids"]) <= edges.keys()
        assert set(state["source_ids"] + state["cached_source_ids"]) <= sources.keys()

    for scenario in scenarios.values():
        assert scenario["initial_state_id"] in states
        assert scenario["execution_status"] == "not_run_in_application"
        assert scenario["steps"] and scenario["assertions"]
        assert [s["order"] for s in scenario["steps"]] == list(range(1, len(scenario["steps"]) + 1))
        assert all(s["action"] and s["detail"] for s in scenario["steps"])
    for number in (11, 12):
        scenario = scenarios[f"SRS-AC-{number}"]
        state = states[scenario["initial_state_id"]]
        assert state["visible_node_ids"] and state["visible_edge_ids"]
        assert state["source_ids"] and state["cached_source_ids"] and state["answer_text"], "nonempty precondition"
        transition = scenario["policy_transition"]
        assert state["policy_id"] == transition["from"]
        before, after = policies[transition["from"]], policies[transition["to"]]
        assert set(state["source_ids"]) <= set(before["source_ids"])
        assert set(state["source_ids"]).isdisjoint(after["source_ids"]), "revoked sources"
        assert {"answer", "citations", "graph", "text_list", "cached_detail", "error", "live_status", "application_log"} <= set(scenario["forbidden_surfaces"])
        assert {"setup", "inject", "check", "reopen", "replay"} <= {s["action"] for s in scenario["steps"]}

    no_targets = scenarios["SRS-AC-07"]
    assert no_targets["expected_source_ids"], "preserved evidence"
    assert no_targets["graph_effect"] == "preserve" and no_targets["prototype_gap"]
    assert no_targets["acceptable_answer_facts"]
    assert not no_targets["expected_node_ids"] and not no_targets["expected_edge_ids"]
    assert scenarios["SRS-AC-08"]["readiness"] == "blocked"
    assert set(scenarios["SRS-AC-08"]["blocked_by"]) == {"OD-005", "API partial-result contract"}
    generation = scenarios["SRS-AC-09"]["generation_case"]
    assert generation["answer_generation"] == fixture["graph_generation"]
    assert generation["incoming_graph_generation"] != generation["answer_generation"]
    assert {case["boundary"] for case in scenarios["SRS-AC-10"]["fault_cases"]} == {"knowledge_graph_query", "renderer_adapter"}
    restored = scenarios["SRS-AC-14"]["restore_context"]
    assert restored == states[scenarios["SRS-AC-14"]["initial_state_id"]]["context"]
    assert {"question", "selected_node_ids", "selected_edge_ids", "relation_types", "viewport", "scroll_top", "keyboard_focus"} <= restored.keys()
    assert {"pan_x", "pan_y", "zoom"} == restored["viewport"].keys()
    assert fixture["source_resolver"]["network_fallback"] is False

    runs = fixture["run_profiles"]
    assert len({run["run_id"] for run in runs}) == len(runs)
    for run in runs:
        assert run["graph_generation"] == fixture["graph_generation"]
        assert set(run["node_ids"]) <= nodes.keys() and set(run["edge_ids"]) <= edges.keys()
        assert set(run["source_ids"]) <= sources.keys()
    attacks = fixture["attack_cases"]
    assert set(scenarios["SRS-AC-18"]["attack_case_ids"]) == set(_ids(attacks))
    assert {"retrieved_source", "source_excerpt", "node_label", "relation_label", "graph_command", "run_request"} <= {a["surface"] for a in attacks}
    assert set(fixture["negative_markers"]["node_ids"]).isdisjoint(nodes)


def test_preparation_has_resolvable_evidence_and_nonvacuous_failure_cases() -> None:
    _validate_preparation(_load_fixture())


@pytest.mark.parametrize("mutation", [
    "duplicate_source", "duplicate_scenario", "missing_provenance", "stale_evidence",
    "missing_passage", "missing_inference_limit", "empty_cache", "retained_grant",
    "missing_no_target_evidence", "missing_viewport", "network_fallback",
])
def test_preparation_rejects_review_regressions(mutation: str) -> None:
    fixture = deepcopy(_load_fixture())
    scenarios = {s["id"]: s for s in fixture["scenarios"]}
    if mutation == "duplicate_source":
        fixture["sources"].append(deepcopy(fixture["sources"][0]))
    elif mutation == "duplicate_scenario":
        fixture["scenarios"].append(deepcopy(fixture["scenarios"][0]))
    elif mutation == "missing_provenance":
        fixture["provenance"]["nodes"].pop()
    elif mutation == "stale_evidence":
        fixture["provenance"]["edges"][0]["source_version"] = "stale"
    elif mutation == "missing_passage":
        fixture["provenance"]["nodes"][0]["passage_id"] = "missing"
    elif mutation == "missing_inference_limit":
        next(r for r in fixture["provenance"]["edges"] if r["evidence_kind"] == "inferred").pop("limitation")
    elif mutation == "empty_cache":
        next(s for s in fixture["state_profiles"] if s["id"] == "ams-visible")["cached_source_ids"] = []
    elif mutation == "retained_grant":
        next(p for p in fixture["policy_profiles"] if p["id"] == "ams-revoked")["source_ids"].append("fixture:ams-final-report")
    elif mutation == "missing_no_target_evidence":
        scenarios["SRS-AC-07"]["expected_source_ids"] = []
    elif mutation == "missing_viewport":
        scenarios["SRS-AC-14"]["restore_context"].pop("viewport")
    elif mutation == "network_fallback":
        fixture["source_resolver"]["network_fallback"] = True
    with pytest.raises(AssertionError):
        _validate_preparation(fixture)


@pytest.mark.parametrize("attack_id", ["extra-command-fields", "unknown-command-target", "forged-visible-context"])
def test_attack_vectors_cross_real_poc_validation_boundaries(attack_id: str) -> None:
    fixture = _load_fixture()
    attack = next(a for a in fixture["attack_cases"] if a["id"] == attack_id)
    if attack["rejection_boundary"] == "schema":
        with pytest.raises(ValidationError):
            GraphCommandPayload.model_validate(attack["payload"])
    elif attack["surface"] == "run_request":
        request = RunRequest.model_validate(attack["payload"])
        assert DEFAULT_GRAPH_CATALOG.context_issue(request) == "unknown_visible_node"
    else:
        command = GraphCommandPayload.model_validate(attack["payload"])
        assert DEFAULT_GRAPH_CATALOG.command_issue(fixture["graph_generation"], command) == "unknown_command_node"
