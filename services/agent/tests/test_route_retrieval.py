"""Guide-contract checks; fixtures are fictional and make no source-truth claim."""

import pytest
from pydantic import ValidationError

from aims_agent.route_retrieval import (
    FakeRouteRetrievalProvider,
    RetrievalRequest,
    RetrievalResult,
    route_and_retrieve,
)


def request_data():
    return {
        "question": "  Find the backup decision.  ",
        "context": {"summary": "", "latest_user_prompt": "What about backup?"},
        "decisions": [],
    }


def result_data(status="ok"):
    return {
        "status": status,
        "is_context_persist": True,
        "selected_node_id": "backup node",
        "decisions": ["backup node"],
        "documents": [{
            "source_id": "source:plain id",
            "title": "Fictional backup note",
            "content": "Original fictional text.\nKeep this whitespace.  ",
            "source_url": None,
            "source_revision": "revision one",
            "source_locator": {"pages": [2, 3], "anchor": {"offset": 0}},
            "matched_summary_ids": ["summary/plain"],
        }] if status == "ok" else [],
        "clarification_question": "Which project?" if status == "needs_clarification" else None,
        "error": {"code": "source_revision_mismatch", "message": "Version changed."}
        if status == "error" else None,
    }


@pytest.mark.parametrize("status", ["ok", "needs_clarification", "no_match", "no_results", "error"])
def test_all_five_explicit_scenarios_round_trip(status):
    data = result_data(status)
    result = route_and_retrieve(
        RetrievalRequest.model_validate(request_data()),
        provider=FakeRouteRetrievalProvider(RetrievalResult.model_validate(data)),
    )
    assert result.model_dump() == data
    assert set(result.model_dump()) == {
        "status", "is_context_persist", "selected_node_id", "decisions",
        "documents", "clarification_question", "error",
    }


@pytest.mark.parametrize("update", [
    {"question": "  "}, {"question": 42}, {"decisions": [5]},
    {"context": {"summary": ""}},
    {"context": {"summary": [], "latest_user_prompt": "hi"}},
    {"identity": "admin"},
])
def test_malformed_requests_are_rejected(update):
    with pytest.raises(ValidationError):
        RetrievalRequest.model_validate(request_data() | update)


@pytest.mark.parametrize("update", [
    {"status": "unknown"}, {"is_context_persist": 1},
    {"is_context_persist": None}, {"documents": [], "status": "no_results", "error": {"code": "x", "message": "x"}},
    {"status": "no_match"}, {"clarification_question": "unexpected"},
    {"status": "error", "documents": []},
    {"status": "needs_clarification", "documents": [], "clarification_question": " "},
])
def test_inconsistent_responses_are_rejected(update):
    with pytest.raises(ValidationError):
        RetrievalResult.model_validate(result_data() | update)


@pytest.mark.parametrize("field", ["source_url", "source_revision", "source_locator", "content"])
def test_required_source_fields_cannot_be_omitted(field):
    data = result_data()
    del data["documents"][0][field]
    with pytest.raises(ValidationError):
        RetrievalResult.model_validate(data)


@pytest.mark.parametrize("field", [
    "status", "is_context_persist", "selected_node_id", "decisions", "documents",
    "clarification_question", "error",
])
def test_every_response_field_is_required_even_when_nullable(field):
    data = result_data()
    del data[field]
    with pytest.raises(ValidationError):
        RetrievalResult.model_validate(data)


def test_invalid_provider_result_is_revalidated_before_return():
    invalid = RetrievalResult.model_validate(result_data())
    invalid.status = "error"

    class InvalidProvider:
        def route_and_retrieve(self, request):
            return invalid

    with pytest.raises(ValidationError):
        route_and_retrieve(RetrievalRequest.model_validate(request_data()), provider=InvalidProvider())


def test_null_judgment_on_error_and_terminal_search_are_supported():
    error = result_data("error") | {"is_context_persist": None, "selected_node_id": None}
    assert RetrievalResult.model_validate(error).is_context_persist is None
    terminal = result_data() | {"selected_node_id": None, "decisions": ["leaf"]}
    assert RetrievalResult.model_validate(terminal).model_dump() == terminal


def test_caller_passes_returned_path_and_context_in_followup():
    first_request = RetrievalRequest.model_validate(request_data())
    first_result = route_and_retrieve(
        first_request, provider=FakeRouteRetrievalProvider(RetrievalResult.model_validate(result_data()))
    )
    followup = RetrievalRequest.model_validate(request_data() | {
        "question": "Why that choice?",
        "context": {"summary": "We found the backup choice.", "latest_user_prompt": "Why?"},
        "decisions": first_result.decisions,
    })

    class FollowingProvider:
        def route_and_retrieve(self, request):
            assert request.decisions == ["backup node"]
            assert request.context.summary == "We found the backup choice."
            assert request.context.latest_user_prompt == "Why?"
            return RetrievalResult.model_validate(result_data() | {
                "decisions": ["backup node", "reason"], "selected_node_id": "reason",
            })

    assert route_and_retrieve(followup, provider=FollowingProvider()).decisions == ["backup node", "reason"]
    assert first_request.decisions == []


def test_context_reset_and_pre_route_states_preserve_explicit_provider_decisions():
    request = RetrievalRequest.model_validate(request_data() | {"decisions": ["old"]})
    for status in ["needs_clarification", "error"]:
        data = result_data(status) | {"decisions": ["old"], "selected_node_id": None}
        assert route_and_retrieve(request, provider=FakeRouteRetrievalProvider(
            RetrievalResult.model_validate(data)
        )).decisions == ["old"]
    reset = result_data() | {"is_context_persist": False, "decisions": ["new"], "selected_node_id": "new"}
    assert route_and_retrieve(request, provider=FakeRouteRetrievalProvider(
        RetrievalResult.model_validate(reset)
    )).decisions == ["new"]


def test_input_output_and_fixture_are_isolated_between_calls():
    request = RetrievalRequest.model_validate(request_data())
    scenario = RetrievalResult.model_validate(result_data())
    fake = FakeRouteRetrievalProvider(scenario)
    scenario.documents[0].source_locator["pages"].append(99)
    result = route_and_retrieve(request, provider=fake)
    result.documents[0].source_locator["anchor"]["offset"] = 100
    result.decisions.append("caller edit")
    assert route_and_retrieve(request, provider=fake).model_dump() == result_data()
    assert request.model_dump() == request_data()


def test_provider_cannot_mutate_callers_request_or_later_result():
    request = RetrievalRequest.model_validate(request_data())
    provider_result = RetrievalResult.model_validate(result_data())

    class MutatingProvider:
        def route_and_retrieve(self, received):
            received.decisions.append("secret edit")
            received.context.summary = "changed"
            return provider_result

    result = route_and_retrieve(request, provider=MutatingProvider())
    provider_result.documents[0].content = "changed after return"
    assert request.model_dump() == request_data()
    assert result.model_dump() == result_data()


def test_mutated_invalid_models_are_revalidated_and_exceptions_propagate():
    request = RetrievalRequest.model_validate(request_data())
    request.question = ""
    with pytest.raises(ValidationError):
        route_and_retrieve(request, provider=FakeRouteRetrievalProvider(
            RetrievalResult.model_validate(result_data())
        ))

    class FailingProvider:
        def route_and_retrieve(self, received):
            raise RuntimeError("offline failure")

    with pytest.raises(RuntimeError, match="offline failure"):
        route_and_retrieve(RetrievalRequest.model_validate(request_data()), provider=FailingProvider())
