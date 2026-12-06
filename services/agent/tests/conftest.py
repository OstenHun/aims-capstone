"""Keep synthetic tests independent of ambient credentials and network access."""
import asyncio
import json
import socket
import urllib.request

import httpx2
import pytest


@pytest.fixture
def approved_chat(tmp_path):
    policy = tmp_path / "approved-chat.json"
    address = "https://chat-provider.invalid/v1"
    model = "test-model"
    policy.write_text(json.dumps({
        "purpose": "private-general-chat-v1", "base_url": address, "model": model,
    }), encoding="utf-8")
    return policy, {
        "AIMS_GENERATION_BASE_URL": address,
        "AIMS_GENERATION_MODEL": model,
        "AOLDA_AIMS_API_KEY": "test-only-key",
    }


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject(*args, **kwargs):
        raise AssertionError("Synthetic Agent tests must remain offline")

    monkeypatch.setattr(urllib.request, "urlopen", reject)
    monkeypatch.setattr(socket, "create_connection", reject)
    monkeypatch.setattr(asyncio, "open_connection", reject)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", reject)
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", reject)
    monkeypatch.setenv("AIMS_LLM_ENABLED", "1")
    monkeypatch.setenv("AOLDA_AIMS_API_KEY", "test-only-do-not-publish")
    monkeypatch.setenv("AIMS_LOCAL_DATASET_PATH", "must-not-be-read.json")
