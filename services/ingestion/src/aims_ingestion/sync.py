"""Serialize jobs and checkpoint only a completely processed change window."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import fcntl
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys

from .redact import mask

# Template pages kept in the database, such as "{{프로젝트_로깅}}" or "[최종블로깅] {{활동명}}", are forms
# rather than records: nothing is left of the title once its placeholders and bracketed tag are removed.
_PLACEHOLDER = re.compile(r"\{\{[^{}]+\}\}")
_TAG = re.compile(r"\[[^\[\]]*\]")


def is_template(title):
    return bool(_PLACEHOLDER.search(title)) and not _TAG.sub("", _PLACEHOLDER.sub("", title)).strip()


@dataclass(frozen=True)
class Page:
    id: str
    edited: str
    project: str | None
    status: str | None
    archived: bool
    source_id: str | None
    title: str = ""
    recorded: str | None = None  # Notion `기록일자` start, an ISO date or date-time

    def details(self):
        """Document information shown on the map. A change republishes the page without embedding."""
        # Masked here, not where the page is read: selection compares the name with the configured one.
        return {"project": mask(self.project), "status": self.status, "recorded": self.recorded,
                "source": self.source_id}

    def selected(self, source):
        return (
            not self.archived
            and not is_template(self.title)
            and self.source_id == source.source_id
            and (
                source.project is None
                or (self.project == source.project and self.status == "Done")
            )
        )


def revision(chunks):
    # Include structural boundaries and offsets, even when two blocks have identical text.
    digest = sha256()
    for chunk in chunks:
        digest.update(
            json.dumps(
                [chunk.block_id, chunk.start, chunk.text, chunk.url],
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
        )
        digest.update(b"\n")
    return digest.hexdigest()


def synchronize(mode, database, notion, store):
    if mode not in ("incremental", "full"):
        raise ValueError("Unknown synchronization mode")
    database = Path(database)
    # Hold a kernel-released lock across external writes. SQLite commits remain durable per page.
    with open(database.with_suffix(database.suffix + ".lock"), "a+b") as lock:
        if mode == "full":
            fcntl.flock(lock, fcntl.LOCK_EX)
        else:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"mode": mode, "status": "already_running"}
        with closing(sqlite3.connect(database, isolation_level=None)) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS pages (id TEXT PRIMARY KEY, revision TEXT)"
            )
            return _sync(mode, db, notion, store)


def _sync(mode, db, notion, store):
    started = datetime.now(timezone.utc)
    store.check()
    notion.check()
    state = dict(db.execute("SELECT key, value FROM state"))
    source_key = json.dumps([notion.source_id, notion.project], ensure_ascii=False)
    if state.get("source", source_key) != source_key:
        raise ValueError("Checkpoint belongs to a different Notion scope")
    db.execute("INSERT OR IGNORE INTO state VALUES ('source', ?)", (source_key,))
    full = mode == "full" or "checkpoint" not in state
    since = None
    if not full:
        # Notion edit times have minute precision. Replay an overlapping window.
        lower = datetime.fromisoformat(state["checkpoint"]) - timedelta(minutes=5)
        since = lower.isoformat(timespec="milliseconds")
    if full:
        # A restored checkpoint volume and a restored search collection may have different ages.
        # Another data source may share the collection. Reconcile only this source's documents.
        for page_id in store.published_pages(source=notion.source_id):
            db.execute("INSERT OR IGNORE INTO pages VALUES (?, NULL)", (page_id,))
    seen = set()
    counts = dict(published=0, withdrawn=0, unchanged=0, failed=0)
    failure = None
    max_edit_to_publish = None

    def withdraw(page_id):
        if db.execute("SELECT 1 FROM pages WHERE id=?", (page_id,)).fetchone():
            # A page moved to another data source is that source's now; only forget it here.
            if not store.belongs_to_other_source(page_id, notion.source_id):
                store.withdraw(page_id)
                counts["withdrawn"] += 1
            db.execute("DELETE FROM pages WHERE id=?", (page_id,))

    def process(candidate):
        nonlocal max_edit_to_publish
        prior = db.execute(
            "SELECT revision FROM pages WHERE id=?", (candidate.id,)
        ).fetchone()
        if not candidate.selected(notion) and prior is None:
            return
        # Re-read membership and edit time before/after fetching the paginated block tree.
        page = notion.page(candidate.id)
        if page is None or not page.selected(notion):
            withdraw(candidate.id)
            return
        chunks = notion.chunks(page.id)
        latest = notion.page(page.id)
        if latest is None or not latest.selected(notion):
            withdraw(page.id)
            return
        if page.edited != latest.edited or page != latest:
            raise RuntimeError("Page edited during block traversal")
        version = revision(chunks)
        # Title and document information require a manifest update but do not invalidate identical
        # body vectors. Including them here makes a property-only edit count as a change.
        details = {**page.details(), "audience": list(notion.audience)}
        checkpoint_version = sha256(
            json.dumps([version, page.title, details], sort_keys=True).encode()
        ).hexdigest()
        if not full and prior == (checkpoint_version,):
            counts["unchanged"] += 1
            return
        # Persist intent before any externally visible write, including the first publication.
        db.execute("INSERT OR REPLACE INTO pages VALUES (?, NULL)", (page.id,))
        store.publish(page.id, version, chunks, title=page.title, **details)
        db.execute("UPDATE pages SET revision=? WHERE id=?", (checkpoint_version, page.id))
        counts["published"] += 1
        if chunks and prior != (checkpoint_version,):
            edited_at = datetime.fromisoformat(page.edited)
            lag = max(0.0, (datetime.now(timezone.utc) - edited_at).total_seconds())
            max_edit_to_publish = max(max_edit_to_publish or 0.0, lag)

    for page in notion.pages(since):
        seen.add(page.id)
        try:
            process(page)
        except Exception as exc:
            counts["failed"] += 1
            failure = failure or exc
            # The final traceback shows only the first failure. Name every page that needs a rerun,
            # without copying text supplied by the remote service.
            status = getattr(exc, "code", None) or getattr(exc.__cause__, "code", None)
            print(
                json.dumps({"failed": page.id, "error": type(exc).__name__, "status": status}),
                file=sys.stderr,
                flush=True,
            )

    if full:
        # Reconcile only after every query result page has been read successfully.
        for (page_id,) in db.execute("SELECT id FROM pages").fetchall():
            if page_id not in seen:
                withdraw(page_id)
    if failure is not None:
        print(json.dumps({"mode": mode, **counts}), flush=True)
        raise failure
    checkpoint = started.isoformat(timespec="milliseconds")
    db.execute("INSERT OR REPLACE INTO state VALUES ('checkpoint', ?)", (checkpoint,))
    return {
        "mode": "full" if full else "incremental",
        "window_start": since,
        "max_edit_to_publish_seconds": max_edit_to_publish,
        "last_success": datetime.now(timezone.utc).isoformat(),
        **counts,
    }
