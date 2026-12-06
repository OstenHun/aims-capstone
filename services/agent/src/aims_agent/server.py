"""합성 HTTP 서버. Uvicorn의 연결 대기 전에 Agent 실행을 취소한다."""
import argparse
import os
import socket
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
import uvicorn

from .app import create_app, create_demo_app
from .member_retrieval import MemberRoster, member_authenticator
from .runner import RunBudget
from .retrieval import RetrievalIndex


def mount_web(app: FastAPI, directory: Path) -> None:
    """명시한 정적 빌드만 API 뒤에 연결한다. Origin/Host·신원 검사는 바꾸지 않는다."""
    directory = directory.resolve(strict=True)
    if not (directory / "index.html").is_file():
        raise ValueError("Web directory must contain a built index.html")
    app.mount("/", StaticFiles(directory=directory, html=True), name="product-web")


class AgentServer(uvicorn.Server):
    def __init__(self, app: FastAPI, *, host: str = "127.0.0.1", port: int = 8001, log_level: str = "info"):
        self._agent_app = app
        super().__init__(uvicorn.Config(app, host=host, port=port, log_level=log_level, lifespan="on"))

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        # 기본 Uvicorn은 모든 HTTP 요청이 끝난 뒤 lifespan.shutdown을 보낸다.
        # 그 전에 접수를 닫고 취소해야 SSE가 실행 deadline까지 계속되지 않는다.
        try:
            await self._agent_app.state.stop_runs()
        finally:
            await super().shutdown(sockets=sockets)


def _reports(values):
    """The report collection, or None: reports are optional, so a half-made setting turns them off
    rather than stopping the question server."""
    from .qdrant_store import ReportStore

    try:
        return ReportStore.from_env(values)
    except ValueError as exc:
        print(f"Reader reports are off: {exc}", flush=True)
        return None


def _member_answerer(values):
    """The generated-answer writer when an approval file is set (AIMS_MEMBER_ANSWER_POLICY), else None."""
    policy = values.get("AIMS_MEMBER_ANSWER_POLICY", "").strip()
    if not policy:
        return None
    # Generated answers send verified member excerpts to the gateway, so they need their own
    # approval file (purpose member-document-answers-v1) besides the model settings.
    from .member_answers import MemberAnswerer, MemberAnswerSettings

    return MemberAnswerer(MemberAnswerSettings.from_environment(values, policy=Path(policy)),
                          effort=values.get("AIMS_MEMBER_REASONING_EFFORT", "").strip())


def _member_budget(answerer):
    # A generated answer reads at most seven times: the search and the blocks around the matches (twice
    # when a selection holds nothing), and one check of every block before the model and one before
    # publishing. Four match groups of up to 1,600 characters plus a short heading line. All share one 30-second deadline.
    return (RunBudget(timeout_seconds=30, max_calls=7, max_excerpt_chars=7000) if answerer
            else RunBudget(timeout_seconds=30))


def build_app(*, conversation_db=None, web=None, retrieval_demo=False, qdrant=False, demo=False,
              general_chat_policy: Path | None = None, environ=None):
    values = os.environ if environ is None else environ
    if general_chat_policy is not None and conversation_db is None:
        raise ValueError("--general-chat-policy requires --conversation-db")
    if web is not None and not (Path(web) / "index.html").is_file():
        raise ValueError("Web directory must contain a built index.html")
    if qdrant and demo:
        raise ValueError("The demo reads only its made-up records; it cannot also read Qdrant.")
    if (qdrant or demo) and (conversation_db is not None or retrieval_demo):
        raise ValueError("The local workspaces are separate server modes.")
    if demo:
        from .demo import DemoVisitors, demo_member, load_demo
        from .member_graph import MemberGraph

        store, organization = load_demo()
        # Anyone may ask the demo, so it never calls the model gateway, even where its settings are set:
        # answers are the matched excerpts themselves.
        app = create_app(authenticate=demo_member, member_store=store,
                         graph=MemberGraph(store, organization=organization), budget=_member_budget(None))
        app.add_middleware(DemoVisitors)
    elif qdrant:
        from .member_graph import MemberGraph, Organization
        from .qdrant_store import QdrantStore

        roster_path = values.get("AIMS_MEMBER_ROSTER")
        authenticate = member_authenticator(values.get("AIMS_MEMBER_GATEWAY_KEY", ""),
                                            values.get("AIMS_PUBLIC_ORIGIN", ""),
                                            MemberRoster.from_file(roster_path) if roster_path else None)
        store = QdrantStore.from_env(values)
        store.check()
        answerer = _member_answerer(values)
        budget = _member_budget(answerer)
        app = create_app(authenticate=authenticate, member_store=store, member_answerer=answerer,
                         # Readers report wrong project nodes into their own collection (AIMS_REPORTS_COLLECTION),
                         # with a key that may write only that collection.
                         graph=MemberGraph(store, organization=Organization.load(values.get("AIMS_ORGANIZATION") or None),
                                           reports=_reports(values)),
                         budget=budget)
    else:
        retrieval = RetrievalIndex.synthetic() if retrieval_demo else None
        app = create_demo_app(retrieval=retrieval)
    if conversation_db is not None:
        from .thread_http import install_private_threads

        path = Path(conversation_db).resolve()
        if web is not None and path.is_relative_to(Path(web).resolve()):
            raise ValueError("Keep the private conversation database outside the static web directory.")
        key = values.get("AIMS_CONVERSATION_KEY", "")
        if general_chat_policy is None:
            install_private_threads(app, path, key)
        else:
            from .chat import ChatSettings, LiteLLMChat

            settings = ChatSettings.from_environment(values, policy=general_chat_policy)
            install_private_threads(app, path, key, generator=LiteLLMChat(settings),
                                    budget=RunBudget(timeout_seconds=settings.timeout_seconds))
    if web is not None:
        mount_web(app, Path(web))
    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--web", type=Path, help="serve the product web export directory on the Agent origin")
    parser.add_argument("--conversation-db", type=Path, help="enable local private drafts in this SQLite file")
    parser.add_argument("--general-chat-policy", type=Path, help="enable local general chat with the approved policy file")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--qdrant", action="store_true", help="search published Notion documents as a member")
    modes.add_argument("--retrieval-demo", action="store_true", help="enable local synthetic retrieval conversations")
    modes.add_argument("--demo", action="store_true",
                       help="serve the member map and search over made-up club records (no Qdrant, no login)")
    args = parser.parse_args(argv)
    if not (args.qdrant or args.demo) and args.host not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("Only the member and demo servers may listen outside loopback.")
    try:
        app = build_app(conversation_db=args.conversation_db, web=args.web, retrieval_demo=args.retrieval_demo,
                        qdrant=args.qdrant, demo=args.demo, general_chat_policy=args.general_chat_policy)
    except ValueError as exc:
        parser.error(str(exc))
    AgentServer(app, host=args.host, port=args.port).run()


if __name__ == "__main__":
    main()
