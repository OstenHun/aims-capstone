"""Regression checks for the real CLI entry point and its SSE output."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from aims_agent.models import Event


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PACKAGE_ROOT / "src"
UNKNOWN_QUESTION = "없는 프로젝트에 대해 알려줘"
EXPECTED_QUOTE = "합성 테스트 프로젝트는 근거 조회와 정확한 원문 인용을 검증하는 가상 사례다."


def run_cli(*arguments: str) -> list[Event]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(SOURCE_ROOT)
    result = subprocess.run(
        [sys.executable, "-m", "aims_agent", *arguments],
        cwd=PACKAGE_ROOT,
        env=environment,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")

    output = result.stdout.decode("utf-8")
    assert output.endswith(("\n\n", "\r\n\r\n"))
    output = output.replace("\r\n", "\n")
    assert "\r" not in output

    events = []
    for frame in output.removesuffix("\n\n").split("\n\n"):
        id_line, event_line, data_line = frame.split("\n")
        event = Event.model_validate(json.loads(data_line.removeprefix("data: ")))
        assert id_line == f"id: {event.seq}"
        assert event_line == f"event: {event.type}"
        assert data_line.startswith("data: ")
        events.append(event)

    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    run_ids = {event.run_id for event in events}
    assert len(run_ids) == 1
    assert re.fullmatch(r"run-[0-9a-f]{32}", run_ids.pop())
    terminal_events = [
        event for event in events
        if event.type in {"run.completed", "run.error", "run.cancelled"}
    ]
    assert terminal_events == [events[-1]]
    return events


def test_default_question_prints_quoted_answer_with_citation():
    events = run_cli()
    assert [event.type for event in events] == [
        "run.started",
        "graph.noop",
        "answer.started",
        "answer.delta",
        "answer.completed",
        "run.completed",
    ]

    citation = events[2].payload["citations"][0]
    assert citation["source_id"] == "synthetic-source-test"
    assert citation["source_version"] == "synthetic-revision-1"
    assert citation["locator"] == {"block_id": "synthetic-block-goal", "start": 0, "end": 43}
    assert events[2].payload["claims"] == [
        {"part_index": 0, "evidence_ids": [citation["evidence_id"]]}
    ]
    assert events[3].payload["text"] == "합성 문서의 발췌: " + EXPECTED_QUOTE
    assert events[-1].payload["outcome"] == "answered"


def test_unknown_question_prints_abstention_without_answer():
    events = run_cli(UNKNOWN_QUESTION)
    assert [event.type for event in events] == [
        "run.started",
        "graph.noop",
        "run.completed",
    ]
    assert events[1].payload["reason_code"] == "no_evidence"
    assert events[-1].payload == {"outcome": "abstained", "reason_code": "no_evidence"}


@pytest.mark.parametrize("missing_setting", ["AOLDA_AIMS_API_KEY", "AIMS_LLM_BASE_URL", "AIMS_LLM_MODEL"])
def test_explicit_llm_mode_requires_settings_before_any_sse(missing_setting):
    environment = {
        **os.environ,
        "PYTHONPATH": str(SOURCE_ROOT),
        "AOLDA_AIMS_API_KEY": "test-only",
        "AIMS_LLM_BASE_URL": "https://llm.aolda.net/v1",
        "AIMS_LLM_MODEL": "aolda/aolda-routing-v1",
        "AIMS_LLM_TIMEOUT_SECONDS": "30",
        "AIMS_LLM_MAX_OUTPUT_TOKENS": "512",
    }
    environment.pop(missing_setting)
    result = subprocess.run(
        [sys.executable, "-m", "aims_agent", "--llm"],
        cwd=PACKAGE_ROOT, env=environment, capture_output=True, timeout=10,
    )
    assert result.returncode == 2
    assert result.stdout == b""
    assert f"{missing_setting} is required".encode() in result.stderr


def test_default_cli_runs_without_optional_service_imports():
    script = f'''
import importlib.abc
import runpy
import sys

class NoLLM(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in {"httpx2", "fastapi", "starlette", "uvicorn", "anyio", "aims_agent.aolda_gateway", "aims_agent.app"}:
            raise AssertionError("Default CLI must not import optional service code")

sys.meta_path.insert(0, NoLLM())
sys.path.insert(0, {str(SOURCE_ROOT)!r})
sys.argv = ["aims_agent"]
runpy.run_module("aims_agent", run_name="__main__")
'''
    result = subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=PACKAGE_ROOT, capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert b"event: answer.completed" in result.stdout
    assert b"event: run.completed" in result.stdout
