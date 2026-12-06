"""Keep collection and tests offline and independent of private configuration."""
import httpx2
import pytest

from .real_format_factory import build_real_format_pack, write_pack


def _reject_network(*args, **kwargs):
    raise AssertionError("Network access is disabled in the default backend tests")


def pytest_configure(config):
    # Configure before test modules import app.py and create its default app.
    isolation = pytest.MonkeyPatch()
    isolation.setenv("AIMS_LLM_ENABLED", "0")
    isolation.delenv("AOLDA_AIMS_API_KEY", raising=False)
    # Block real HTTP at the transport boundary. Patching every socket connect
    # would also disable the loopback socketpair used by asyncio on Windows.
    isolation.setattr(httpx2.HTTPTransport, "handle_request", _reject_network)
    isolation.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", _reject_network)
    config.add_cleanup(isolation.undo)


@pytest.fixture(autouse=True)
def isolated_dataset_environment(monkeypatch):
    monkeypatch.setenv("AIMS_LLM_ENABLED", "0")
    for name in (
        "AOLDA_AIMS_API_KEY", "AIMS_LLM_BASE_URL", "AIMS_LLM_MODEL",
        "AIMS_LLM_TIMEOUT_SECONDS", "AIMS_LLM_MAX_OUTPUT_TOKENS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("AIMS_LOCAL_DATASET_PATH", raising=False)
    monkeypatch.delenv("AIMS_LOCAL_DATASETS", raising=False)


@pytest.fixture
def authored_real_pack(tmp_path, monkeypatch, isolated_dataset_environment):
    path = tmp_path / "authored-real-format.json"
    pack = build_real_format_pack()
    write_pack(path, pack)
    monkeypatch.setenv("AIMS_LOCAL_DATASET_PATH", str(path))
    return path, pack
