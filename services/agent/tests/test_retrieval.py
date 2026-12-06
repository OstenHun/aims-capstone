from aims_agent.retrieval import Context, RetrievalIndex


def test_route_and_retrieve_continues_from_project_then_stays_at_leaf():
    index = RetrievalIndex.synthetic()
    first = index.route_and_retrieve("AMS에서 장기저장으로 무엇을 선택했나요?", Context(), ())
    assert first.status == "ok"
    assert first.decisions == ("project-ams",)
    assert first.documents[0].block_id == "synthetic-block-retention"

    second = index.route_and_retrieve("그 이유는?", Context("AMS 장기저장"), first.decisions)
    assert second.is_context_persist
    assert second.decisions == ("project-ams", "retention")
    assert second.documents == first.documents
    third = index.route_and_retrieve("Thanos는?", Context("AMS 장기저장"), second.decisions)
    assert third.selected_node_id is None
    assert third.decisions == second.decisions


def test_route_clarifies_and_does_not_broaden_an_empty_scope():
    index = RetrievalIndex.synthetic()
    first = index.route_and_retrieve("AMS", Context(), ())
    assert first.status == "needs_clarification"
    assert first.decisions == ()
    assert first.clarification_question

    empty = index.route_and_retrieve("AMS의 데이터베이스는?", Context(), ())
    assert empty.status == "no_results"
    assert empty.decisions == ("project-ams",)
    assert not empty.documents

    unknown = index.route_and_retrieve("우주선의 추진 방식", Context(), empty.decisions)
    assert unknown.status == "no_match"
    assert unknown.decisions == empty.decisions


def test_explicit_topic_switch_restarts_and_invalid_path_fails_closed():
    index = RetrievalIndex.synthetic()
    result = index.route_and_retrieve("테스트 목표는?", Context("AMS 장기저장"), ("project-ams", "retention"))
    assert result.status == "ok"
    assert not result.is_context_persist
    assert result.decisions == ("project-test",)
    bad = index.route_and_retrieve("Thanos", Context(), ("retention",))
    assert (bad.status, bad.error_code, bad.documents) == ("error", "INVALID_PATH", ())


def test_clarification_can_complete_a_multiword_signal():
    index = RetrievalIndex.synthetic()
    result = index.route_and_retrieve("보존", Context(pending_question="AMS 장기"), ())
    assert result.status == "ok"
    assert result.documents[0].block_id == "synthetic-block-retention"
