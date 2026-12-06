"""Export the canonical AIMS request and stream-event JSON Schema bundle."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from aims_graph_agent.schemas import (
    PROTOCOL_VERSION,
    RunRequest,
    STREAM_EVENT_ADAPTER,
)


def build_contract_bundle() -> dict[str, object]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "AIMS Graph View Agent protocol contract",
        "protocol_version": PROTOCOL_VERSION,
        "request": RunRequest.model_json_schema(mode="validation"),
        "stream_event": STREAM_EVENT_ADAPTER.json_schema(mode="validation"),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(build_contract_bundle(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
