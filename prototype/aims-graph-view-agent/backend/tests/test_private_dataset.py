"""Explicitly opt-in local integration; never emit private source content."""
from __future__ import annotations

import os

import pytest

from aims_graph_agent.dataset_loader import (
    REAL_DATASET_ID,
    REAL_GENERATION,
    resolve_excerpt,
    snapshot,
)


@pytest.mark.skipif(
    os.getenv("AIMS_RUN_PRIVATE_DATA_TESTS") != "1",
    reason="Private integration requires AIMS_RUN_PRIVATE_DATA_TESTS=1 and AIMS_LOCAL_DATASET_PATH",
)
def test_explicit_private_pack_validates_and_all_projected_refs_resolve() -> None:
    if not os.getenv("AIMS_LOCAL_DATASET_PATH"):
        pytest.fail("Set an absolute AIMS_LOCAL_DATASET_PATH for the opted-in integration", pytrace=False)
    # Use explicit checks and suppress tracebacks so failures do not interpolate
    # private dictionaries, passages, source IDs, or local paths into test logs.
    try:
        body = snapshot(mode="real", dataset_id=REAL_DATASET_ID, generation=REAL_GENERATION)
        if not body["graph"]["nodes"] or not body["sources"]:
            pytest.fail("Private pack has no usable runtime graph or sources", pytrace=False)
        for entity in [*body["graph"]["nodes"], *body["graph"]["edges"]]:
            for ref in entity["evidence_refs"]:
                result = resolve_excerpt(
                    mode="real", dataset_id=REAL_DATASET_ID, generation=REAL_GENERATION,
                    source_id=ref["source_id"], excerpt_id=ref["excerpt_id"],
                    version=ref["source_version"], dataset_sha256=body["dataset_sha256"],
                )
                if result["source"]["status"] != "approval_not_provided" or result["source"]["notion_verification"] != "unverified":
                    pytest.fail("Private pack trust metadata changed", pytrace=False)
    except Exception as exc:
        pytest.fail(f"Private integration failed ({type(exc).__name__}); source content omitted", pytrace=False)
