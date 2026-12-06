"""Test-only SSE parsing helpers."""

from __future__ import annotations

import json
from typing import Any


def parse_sse(body: str | bytes) -> list[dict[str, Any]]:
    if isinstance(body, bytes):
        body = body.decode("utf-8")
    normalized = body.replace("\r\n", "\n")
    parsed: list[dict[str, Any]] = []

    for block in normalized.split("\n\n"):
        if not block.strip():
            continue
        event_name: str | None = None
        event_id: str | None = None
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith(":"):
                continue
            field, separator, value = line.partition(":")
            if not separator:
                continue
            value = value[1:] if value.startswith(" ") else value
            if field == "event":
                event_name = value
            elif field == "id":
                event_id = value
            elif field == "data":
                data_lines.append(value)

        if not data_lines:
            continue
        data = json.loads("\n".join(data_lines))
        assert event_name == data["type"]
        assert event_id == str(data["seq"])
        parsed.append(data)

    return parsed
