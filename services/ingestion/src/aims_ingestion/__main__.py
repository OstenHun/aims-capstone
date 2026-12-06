"""Perform one synchronization window against the configured AIMS collection."""

import argparse
from contextlib import ExitStack, contextmanager, nullcontext
import fcntl
import json
import os
from pathlib import Path
import re
import traceback
from uuid import UUID
from time import sleep

from .notion import Notion
from .sync import synchronize


def _wait_out_rate_limit(embed, pause=sleep):
    # The embedding gateway limits tokens per minute and has kept refusing for ten minutes at a
    # time. A page that fails halfway is embedded again from its first excerpt, so wait one
    # window at a time, for about fifteen minutes, instead of failing the page.
    def paced(texts):
        for attempt in range(15):
            try:
                return embed(texts)
            except Exception as exc:
                if getattr(exc.__cause__, "code", None) != 429 or attempt == 14:
                    raise
                pause(65)

    return paced


GROUP = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


def _sources(environ):
    """Data sources to synchronize, in order. Running them one after another in one job keeps two
    runs from writing the same collection at once, so a page moving between sources is safe."""
    listed = environ.get("AIMS_NOTION_SOURCES")
    if listed is None:
        # One source configured by the original variables.
        return [{"id": environ["NOTION_DATA_SOURCE_ID"], "state": environ["AIMS_SYNC_DB"],
                 "audience": environ.get("AIMS_SOURCE_AUDIENCE", "aolda-members")}]
    sources = json.loads(listed)
    if not isinstance(sources, list) or not sources:
        raise ValueError("AIMS_NOTION_SOURCES must be a non-empty JSON list")
    ids, states = set(), set()
    for source in sources:
        if not isinstance(source, dict) or not {"id", "state"} <= source.keys():
            raise ValueError("Each AIMS_NOTION_SOURCES entry needs an id and a state file")
        # A malformed ID is a settings mistake, refused before anything runs rather than skipped.
        # One source with two entries would give its pages two audiences, the later one winning.
        source_id = str(UUID(source["id"]))
        # Compare and use the same resolved path, so links or "." cannot make two names for one file.
        source["state"] = os.path.realpath(source["state"])
        state = Path(source["state"])
        if source_id in ids or state in states:
            raise ValueError("Each data source appears once, with its own state file")
        ids.add(source_id)
        states.add(state)
    if len(sources) > 1:
        # The shared lock sits in the one state directory, whatever order the list takes, and must not
        # be a state file's own lock.
        if len({state.parent for state in states}) > 1 or any(state.name == "sources" for state in states):
            raise ValueError("Several sources keep their state files, none named 'sources', in one directory")
    return sources


@contextmanager
def _sources_lock(path, mode):
    """The full and incremental jobs take turns over all sources, so one never withdraws a page the
    other just published while it moves between sources. The full job waits; an incremental run skips."""
    with open(path, "a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX if mode == "full" else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def _audience(value):
    # Reader groups for every page of a source. Changing it rewrites payloads at the next full run.
    groups = [group.strip() for group in value.split(",")]
    if not all(GROUP.fullmatch(group) for group in groups):
        raise ValueError("Audience must list lowercase group names separated by commas")
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("incremental", "full", "backfill-keywords"))
    args = parser.parse_args()
    if args.mode == "backfill-keywords":
        _backfill_keywords(parser)
        return
    scope = os.environ.get("NOTION_PAGE_SCOPE", "project-done")
    if scope not in ("project-done", "all"):
        parser.error("NOTION_PAGE_SCOPE must be project-done or all")
    try:
        sources = _sources(os.environ)
        audiences = [_audience(source.get("audience", "aolda-members")) for source in sources]
    except (KeyError, ValueError) as exc:
        parser.error(f"Invalid data source settings: {exc}")
    if scope != "all" and (len(sources) > 1 or {"project_property", "recorded_property"} & sources[0].keys()):
        # The project-and-status filter reads the project board's own properties, in every mode.
        parser.error("Several data sources or custom properties require NOTION_PAGE_SCOPE=all")
    from aims_agent.qdrant_store import Chunk, QdrantStore

    store = QdrantStore.from_env()
    store._embed = _wait_out_rate_limit(store._embed)
    # Per-source state locks are enough for one source; several share one lock beside the first state.
    shared = _sources_lock(Path(sources[0]["state"]).parent / "sources.lock", args.mode)         if len(sources) > 1 else nullcontext(True)
    with shared as running:
        if not running:
            print(json.dumps({"mode": args.mode, "status": "already_running"}), flush=True)
            return
        _run(args.mode, sources, audiences, scope, store, Chunk)


def _backfill_keywords(parser):
    """Fill the keyword side collection from what is already published: no Notion reads, no embeddings.
    It waits for and then holds every lock the synchronization jobs take (the shared one and each
    source's), so no page is published or withdrawn while it writes and sweeps."""
    try:
        sources = _sources(os.environ)
    except (KeyError, ValueError) as exc:
        parser.error(f"Invalid data source settings: {exc}")
    from aims_agent.qdrant_store import QdrantStore

    store = QdrantStore.from_env()
    paths = [Path(source["state"]) for source in sources]
    locks = ([paths[0].parent / "sources.lock"] if len(sources) > 1 else []) + [
        path.with_suffix(path.suffix + ".lock") for path in paths]
    with ExitStack() as stack:
        for path in locks:
            lock = stack.enter_context(open(path, "a+b"))
            fcntl.flock(lock, fcntl.LOCK_EX)
        print(json.dumps({"mode": "backfill-keywords", **store.backfill_keywords()}), flush=True)


def _run(mode, sources, audiences, scope, store, chunk_type):
    failed = False
    for source, audience in zip(sources, audiences, strict=True):
        # A failing source must not keep the others from being synchronized.
        try:
            client = Notion(
                os.environ["NOTION_TOKEN"],
                source["id"],
                None
                if scope == "all"
                else os.environ.get(
                    "NOTION_PROJECT_NAME", "AIMS(Aolda Intelligence Management System)"
                ),
                chunk_type,
                audience,
                source.get("project_property", "프로젝트명"),
                source.get("recorded_property", "기록일자"),
            )
            stats = synchronize(mode, source["state"], client, store)
        except Exception as exc:
            failed = True
            traceback.print_exc()
            stats = {"mode": mode, "status": "failed", "error": type(exc).__name__}
        print(json.dumps({"source": source["id"], **stats}, ensure_ascii=False), flush=True)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
