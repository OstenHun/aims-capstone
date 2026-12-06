"""The documented CLI composes opt-in chat and persistence on loopback."""

import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from http.client import HTTPResponse
from io import BytesIO
from uuid import uuid4

import pytest

from aims_agent.private_run_store import PRODUCT_PROTOCOL
from aims_agent.server import build_app, main

CONVERSATION_KEY = "q" * 64


def test_default_stays_offline_and_chat_configuration_fails_before_serving(
    tmp_path, monkeypatch, approved_chat
):
    policy, env = approved_chat
    db = tmp_path / "chat.db"
    app = build_app()
    assert not hasattr(app.state, "private_generator")
    with pytest.raises(ValueError, match="requires --conversation-db"):
        build_app(general_chat_policy=policy)
    with pytest.raises(ValueError, match="required"):
        build_app(general_chat_policy=policy, conversation_db=db, environ={})
    with pytest.raises(ValueError, match="Could not load"):
        build_app(general_chat_policy=tmp_path / "missing.json", conversation_db=db, environ=env)
    wrong_purpose = tmp_path / "responses.json"
    response_policy = json.loads(policy.read_text(encoding="utf-8"))
    del response_policy["purpose"]
    wrong_purpose.write_text(json.dumps(response_policy), encoding="utf-8")
    with pytest.raises(ValueError, match="approved"):
        build_app(general_chat_policy=wrong_purpose, conversation_db=db, environ=env)
    for override in ({"AIMS_GENERATION_BASE_URL": "https://other-provider.invalid/v1"},
                     {"AIMS_GENERATION_MODEL": "other-model"}):
        with pytest.raises(ValueError, match="approved"):
            build_app(general_chat_policy=policy, conversation_db=db, environ={**env, **override})
    with pytest.raises(ValueError, match="HTTPS /v1"):
        build_app(
            general_chat_policy=policy,
            conversation_db=db,
            environ={
                **env,
                "AIMS_GENERATION_BASE_URL": "https://chat-provider.invalid/manage/llm",
            },
        )
    with pytest.raises(ValueError, match="must contain a readable CA bundle"):
        build_app(general_chat_policy=policy, conversation_db=db,
                  environ={**env, "AIMS_GENERATION_CA_FILE": str(tmp_path / "missing-ca.pem"),
                           "AIMS_CONVERSATION_KEY": CONVERSATION_KEY})
    monkeypatch.delenv("AOLDA_AIMS_API_KEY", raising=False)
    with pytest.raises(SystemExit) as exc:
        main(["--general-chat-policy", str(policy), "--conversation-db", str(db)])
    assert exc.value.code == 2
    assert not db.exists()


def test_standard_command_restores_exact_saved_dialogue_after_process_restart(tmp_path, approved_chat):
    policy, model_environment = approved_chat
    # Only the test process gets a mock LLM transport.
    (tmp_path / "sitecustomize.py").write_text(
        """
import json, os
from pathlib import Path
import httpx2
original = httpx2.AsyncClient.__init__
def respond(request):
    assert str(request.url) == os.environ["AIMS_GENERATION_BASE_URL"] + "/chat/completions"
    assert request.headers["authorization"] == "Bearer test-only-key"
    assert b"test-only-key" not in request.content
    payload = json.loads(request.content)
    assert payload["store"] is False and payload["stream"] is False
    with Path(os.environ["TEST_LLM_CALLS"]).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, ensure_ascii=False) + "\\n")
    text = "저장할 답변: " + payload["messages"][-1]["content"]
    return httpx2.Response(200, json={"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":text}}]})
def init(self, *args, **kwargs):
    kwargs["transport"] = httpx2.MockTransport(respond)
    original(self, *args, **kwargs)
httpx2.AsyncClient.__init__ = init
""",
        encoding="utf-8",
    )
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<h1>Application export</h1>", encoding="utf-8")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    calls = tmp_path / "calls.jsonl"
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            (str(tmp_path), str(Path(__file__).resolve().parents[1] / "src"))
        ),
        "AIMS_CONVERSATION_KEY": CONVERSATION_KEY,
        **model_environment,
        "TEST_LLM_CALLS": str(calls),
    }
    command = [
        sys.executable,
        "-m",
        "aims_agent.server",
        "--port",
        str(port),
        "--conversation-db",
        str(tmp_path / "chat.db"),
        "--general-chat-policy",
        str(policy),
        "--web",
        str(web),
    ]
    credential = base64.b64encode(f"aims:{CONVERSATION_KEY}".encode()).decode()

    def request(path, body=None, status=200):
        data = json.dumps(body).encode() if body is not None else b""
        method = "POST" if body is not None else "GET"
        headers = (
            f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            f"Authorization: Basic {credential}\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(data)}\r\nConnection: close\r\n\r\n"
        ).encode()
        with socket.socket() as connection:
            connection.settimeout(2)
            connection.connect(("127.0.0.1", port))
            connection.sendall(headers + data)
            raw = bytearray()
            while chunk := connection.recv(65536):
                raw.extend(chunk)

        class BufferedResponse:
            def makefile(self, mode):
                return BytesIO(raw)

        with HTTPResponse(BufferedResponse()) as response:
            response.begin()
            assert response.status == status
            return json.loads(response.read())

    def start():
        process = subprocess.Popen(
            command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
        )
        for _ in range(100):
            try:
                if request("/healthz")["conversation_answer_mode"] == "general_chat":
                    return process
            except OSError:
                pass
            if process.poll() is not None:
                raise AssertionError(process.stderr.read().decode())
            time.sleep(0.05)
        process.terminate()
        process.wait(timeout=5)
        raise AssertionError("CLI did not become ready")

    def stop(process):
        process.terminate()
        process.wait(timeout=5)
        process.stderr.close()

    process = start()
    try:
        thread = request(
            "/api/v1/conversations", {"title": "저장 복원 검증"}, status=201
        )["thread_id"]
        result = None
        for question in ("첫 번째 질문", "앞의 질문을 이어서 설명해 줘"):
            payload = {
                "protocol_version": PRODUCT_PROTOCOL,
                "thread_id": thread,
                "client_request_id": str(uuid4()),
                "question": question,
                "scope": {"mode": "all_authorized"},
            }
            if result is None:
                blocked = request("/api/v1/agent/runs", payload, status=409)
                assert (
                    blocked["code"] == "conversation_mode_changed"
                    and not calls.exists()
                )
            payload["expected_answer_mode"] = "general_chat"
            run = request("/api/v1/agent/runs", payload, status=202)["run_id"]
            for _ in range(100):
                result = request("/api/v1/agent/runs/" + run)
                if result["save_state"] != "pending":
                    break
                time.sleep(0.03)
            assert result["state"] == "completed" and result["save_state"] == "saved"
            assert result["answer"]["mode"] == "general_chat"
            assert result["answer"]["claims"] == result["answer"]["citations"] == []
            assert result["answer"]["parts"] == [f"저장할 답변: {question}"]
            assert request("/api/v1/agent/runs", payload, status=202)["run_id"] == run
        before = request("/api/v1/conversations/" + thread)
        assert len(before["messages"]) == 2
        payloads = [
            json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()
        ]
        assert len(payloads) == 2
        assert payloads[1]["messages"][1:3] == [
            {"role": "user", "content": "첫 번째 질문"},
            {"role": "assistant", "content": "저장할 답변: 첫 번째 질문"},
        ]
    finally:
        stop(process)
    process = start()
    try:
        after = request("/api/v1/conversations/" + thread)
        assert after["messages"] == before["messages"]
        assert len(calls.read_text(encoding="utf-8").splitlines()) == 2
    finally:
        stop(process)
