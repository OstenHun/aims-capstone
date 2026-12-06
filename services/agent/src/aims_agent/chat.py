"""Explicit local general chat: user text only, no retrieval or verified citations."""

import asyncio
import json
from collections.abc import Mapping
from dataclasses import InitVar, dataclass, field
from typing import ClassVar
from pathlib import Path
import ssl

import httpx2
from starlette.concurrency import run_in_threadpool

from .aolda_gateway import require_approved_gateway
from .answers import GatewayFailure
from .private_run_worker import PrivateRunWorker
from .private_threads import (
    GENERAL_CHAT_BUNDLE,
    GENERAL_CHAT_GENERATION,
    GENERAL_CHAT_MODE,
    MAX_GENERAL_REPLY_CHARS,
    decode_stored_answer,
    is_general_chat_answer,
    trim_message_text,
)
from .runner import RunFailure, _await_provider


CHAT_POLICY_PURPOSE = "private-general-chat-v1"


@dataclass(frozen=True)
class ChatSettings:
    # Each use of the gateway needs its own approval file; a file for general chat
    # does not allow sending team documents, and the reverse.
    purpose: ClassVar[str] = CHAT_POLICY_PURPOSE
    # Output tokens when AIMS_GENERATION_MAX_OUTPUT_TOKENS is not set, and the most it may be.
    default_output_tokens: ClassVar[int] = 512
    most_output_tokens: ClassVar[int] = 2000
    model: str
    api_key: str = field(repr=False)
    base_url: str
    policy: InitVar[Path]
    timeout_seconds: float = 30
    max_output_tokens: int = 512
    ca_file: Path | None = None

    def __post_init__(self, policy: Path):
        if not self.api_key.strip() or not self.model.strip() or len(self.model) > 200:
            raise ValueError(
                "AOLDA_AIMS_API_KEY and AIMS_GENERATION_MODEL are required"
            )
        if not self.base_url:
            raise ValueError("AIMS_GENERATION_BASE_URL is required")
        require_approved_gateway(
            self.base_url,
            self.model,
            policy=policy,
            base_setting="AIMS_GENERATION_BASE_URL",
            model_setting="AIMS_GENERATION_MODEL",
            purpose=self.purpose,
        )
        if not 0 < self.timeout_seconds <= 30:
            raise ValueError("Generation timeout must be greater than 0 and at most 30")
        if (
            type(self.max_output_tokens) is not int
            or not 1 <= self.max_output_tokens <= self.most_output_tokens
        ):
            raise ValueError(f"Generation output tokens must be between 1 and {self.most_output_tokens}")

    @classmethod
    def from_environment(cls, values: Mapping[str, str], *, policy: Path):
        try:
            timeout = float(values.get("AIMS_GENERATION_TIMEOUT_SECONDS", "30"))
            tokens = int(values.get("AIMS_GENERATION_MAX_OUTPUT_TOKENS", str(cls.default_output_tokens)))
        except ValueError:
            raise ValueError("Generation limits must be numeric") from None
        ca_file = values.get("AIMS_GENERATION_CA_FILE", "").strip()
        return cls(
            model=values.get("AIMS_GENERATION_MODEL", "").strip(),
            api_key=values.get("AOLDA_AIMS_API_KEY", "").strip(),
            base_url=values.get("AIMS_GENERATION_BASE_URL", "").strip().rstrip("/"),
            policy=policy,
            timeout_seconds=timeout,
            max_output_tokens=tokens,
            ca_file=Path(ca_file) if ca_file else None,
        )


INSTRUCTIONS = (
    "사용자의 질문에 한국어로 명확하고 간결하게 답하세요. 같은 대화의 이전 문답을 참고하세요. "
    "이것은 일반 대화이며 팀 문서 검색이나 웹 검색에 연결되어 있지 않습니다. "
    "실제로 확인하지 않은 출처, 문서 인용 ID, 검색 결과나 도구 실행을 만들지 마세요. "
    "확실하지 않은 내용은 불확실하다고 알리세요. 기본적으로 600자 안팎으로 답하세요."
)


class LiteLLMChat:
    def __init__(self, settings, *, transport=None):
        self.settings = settings
        verify = True
        if settings.ca_file is not None:
            try:
                verify = ssl.create_default_context(cafile=str(settings.ca_file))
            except OSError:
                raise ValueError("AIMS_GENERATION_CA_FILE must contain a readable CA bundle") from None
        self.client = httpx2.AsyncClient(
            timeout=settings.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            verify=verify,
            transport=transport,
        )

    async def reply(self, question, history):
        return await self.complete(
            [{"role": "system", "content": INSTRUCTIONS}, *history, {"role": "user", "content": question}],
            MAX_GENERAL_REPLY_CHARS,
        )

    async def complete(self, messages, max_chars, options=None):
        """One non-streaming completion without tools; the reply text, trimmed. options are further request
        fields the caller chose (such as reasoning_effort); they never replace the fixed ones."""
        try:
            async with asyncio.timeout(self.settings.timeout_seconds):
                async with self.client.stream(
                    "POST",
                    self.settings.base_url + "/chat/completions",
                    headers={
                        "Authorization": "Bearer " + self.settings.api_key,
                        "Accept-Encoding": "identity",
                    },
                    json={
                        **(options or {}),
                        "model": self.settings.model,
                        "messages": messages,
                        "max_tokens": self.settings.max_output_tokens,
                        "stream": False,
                        "store": False,
                    },
                ) as response:
                    if response.status_code != 200:
                        raise GatewayFailure()
                    if response.headers.get(
                        "content-encoding", "identity"
                    ).lower().strip() not in ("", "identity"):
                        raise GatewayFailure("invalid_model_output")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > 65_536:
                            raise GatewayFailure("invalid_model_output")
                        body.extend(chunk)
            choices = json.loads(body)["choices"]
            if (
                not isinstance(choices, list)
                or len(choices) != 1
                or choices[0]["finish_reason"] != "stop"
            ):
                raise ValueError()
            message = choices[0]["message"]
            text = message["content"]
            if (
                message["role"] != "assistant"
                or message.get("tool_calls")
                or message.get("function_call")
                or not isinstance(text, str)
                or len(text) > max_chars
            ):
                raise ValueError()
            text = trim_message_text(text)
            if not text:
                raise ValueError()
            text.encode("utf-8")
            return text
        except (TimeoutError, httpx2.TimeoutException):
            raise GatewayFailure("timeout") from None
        except httpx2.HTTPError:
            raise GatewayFailure() from None
        except (ValueError, TypeError, KeyError, IndexError, RecursionError):
            raise GatewayFailure("invalid_model_output") from None

    async def aclose(self):
        await self.client.aclose()


class ChatWorker(PrivateRunWorker):
    answer_mode = GENERAL_CHAT_MODE

    def history(self, owner, thread_id):
        turns = []
        chars = 0
        with self.store.transaction() as db:
            rows = db.execute(
                """SELECT r.question,r.answer FROM private_runs r
                JOIN private_threads t ON t.thread_id=r.thread_id
                WHERE r.thread_id=? AND t.owner=? AND r.state='completed' AND r.save_state='saved'
                ORDER BY r.created_at DESC,r.run_id DESC""",
                (thread_id, owner),
            )
            for row in rows:
                answer = decode_stored_answer(row["answer"])
                if not is_general_chat_answer(answer):
                    continue
                text = answer["parts"][0]
                size = len(row["question"]) + len(text)
                if chars + size > 12000:
                    break
                turns.append(
                    [
                        {"role": "user", "content": row["question"]},
                        {"role": "assistant", "content": text},
                    ]
                )
                chars += size
                if len(turns) == 6:
                    break
        return [message for turn in reversed(turns) for message in turn]

    async def generate_result(self, owner, request, run_id, cancel):
        deadline = asyncio.get_running_loop().time() + self.budget.timeout_seconds
        history = await run_in_threadpool(self.history, owner, request.thread_id)
        if cancel.is_set():
            return {"state": "cancelled"}
        if asyncio.get_running_loop().time() >= deadline:
            return {"state": "error", "error": "timeout"}
        task = self.providers.start(self.generator.reply, request.question, history)
        try:
            text = await _await_provider(task, cancel, deadline, self.providers)
        except RunFailure as exc:
            return (
                {"state": "cancelled"}
                if exc.code == "cancelled"
                else {"state": "error", "error": exc.code}
            )
        except GatewayFailure as exc:
            return {"state": "error", "error": exc.code}
        # Provider cleanup yields too; completion must still obey cancel/deadline.
        if cancel.is_set():
            return {"state": "cancelled"}
        if asyncio.get_running_loop().time() >= deadline:
            return {"state": "error", "error": "timeout"}
        return {
            "state": "completed",
            "answer": {
                "mode": GENERAL_CHAT_MODE,
                "answer_id": "chat-" + run_id,
                "bundle_id": GENERAL_CHAT_BUNDLE,
                "generation": GENERAL_CHAT_GENERATION,
                "claims": [],
                "citations": [],
                "parts": [text],
            },
        }
