from __future__ import annotations

import json
from pathlib import Path

from scripts.export_contract import build_contract_bundle


def test_checked_in_contract_matches_pydantic_models() -> None:
    contract_path = (
        Path(__file__).resolve().parents[2]
        / "contracts"
        / "aims-agent-v1.contract.json"
    )
    checked_in = json.loads(contract_path.read_text(encoding="utf-8"))

    assert checked_in == build_contract_bundle()
