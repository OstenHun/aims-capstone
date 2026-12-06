"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { cancelQuestion, createThread, deleteThread, listThreads, moveThread, openThread, pollRun, saveDraft, submitQuestion,
  ThreadRequestError, type Conversation, type List, type Snapshot } from "../lib/private-threads";
import { SavedExchange, type HistoryGraph } from "./SavedExchange";
import { ThreadTitle } from "./ThreadTitle";
import type { ConversationAnswerMode, ConversationMode } from "../lib/workspace-mode";

type Screen = "list" | "create" | "draft";
type Filter = "active" | "archived";

function threadUrl(id: string | null) {
  const url = new URL(window.location.href);
  if (id) url.searchParams.set("thread", id); else url.searchParams.delete("thread");
  return url;
}

function isThreadUnavailable(cause: unknown) {
  return cause instanceof ThreadRequestError && [401, 404].includes(cause.status);
}

export function ConversationPanel({ snapshot, onCitation, onLeaveThread, mode, onCheckMode }: HistoryGraph &
  { onLeaveThread(): void; mode: ConversationMode; onCheckMode(): void }) {
  const [screen, setScreen] = useState<Screen>("list");
  const [filter, setFilter] = useState<Filter>("active");
  const [page, setPage] = useState<List>({ items: [], next: null });
  const [current, setCurrent] = useState<Snapshot | null>(null);
  const [text, setText] = useState("");
  const [title, setTitle] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [confirmDelete, setConfirmDelete] = useState<Conversation | null>(null);
  const [needsReload, setNeedsReload] = useState(false);
  const [checkAfterCreate, setCheckAfterCreate] = useState(false);
  const locked = useRef(false);
  const workspaceIsClosed = useRef(false);
  const titleChanges = useRef(0);
  const listedTitleChange = useRef(0);
  const [titleVersion, setTitleVersion] = useState(0);
  const accessChanges = useRef(0);
  const displayedThread = useRef<string | null>(null);
  const pendingRequest = useRef<{ thread: string; question: string; revision: string; id: string; mode: ConversationAnswerMode } | null>(null);
  const [cancellation, setCancellation] = useState<{ runId: string; state: "requested" | "unknown" } | null>(null);
  const [pollUnavailable, setPollUnavailable] = useState(false);
  const threadId = current?.thread_id;
  const activeRun = current?.activeRun;
  const dirty = !!current && text !== current.draft;
  const workspaceClosed = mode === "disabled";
  const answerMode = mode === "general_chat" || mode === "example_citations" ? mode : null;

  useLayoutEffect(() => {
    workspaceIsClosed.current = workspaceClosed;
    if (workspaceClosed) accessChanges.current++;
  }, [workspaceClosed]);

  const remember = useCallback((id?: string) => {
    if (displayedThread.current !== (id ?? null)) onLeaveThread();
    setCancellation(null);
    setPollUnavailable(false);
    displayedThread.current = id ?? null;
    window.history.replaceState(window.history.state, "", threadUrl(displayedThread.current));
  }, [onLeaveThread]);

  const clearThreadAccess = useCallback((message: string) => {
    accessChanges.current++;
    setCurrent(null);
    setText("");
    setTitle("");
    setPage({ items: [], next: null });
    setScreen("list");
    setConfirmDelete(null);
    setNeedsReload(false);
    setCheckAfterCreate(false);
    setNotice("");
    remember();
    setError(message);
  }, [remember]);

  useEffect(() => {
    if (workspaceClosed) return;
    let live = true;
    const id = new URLSearchParams(window.location.search).get("thread");
    displayedThread.current = id;
    async function load() {
      try {
        if (id) {
          const row = await openThread(id);
          if (live) { setCurrent(row); setText(row.draft); setScreen("draft"); }
        } else {
          const list = await listThreads("active");
          if (live) setPage(list);
        }
      } catch {
        if (live) setError("대화를 열 수 없습니다. 로컬 대화 키와 서버 연결을 확인하고 목록을 다시 불러오세요.");
      } finally { if (live) setLoading(false); }
    }
    void load();
    function revalidate(event: PageTransitionEvent) { if (event.persisted) window.location.reload(); }
    function followHistory() {
      const target = new URL(window.location.href);
      if (target.searchParams.get("thread") === displayedThread.current) return;
      // A fragment can leave a same-document history entry for a different thread.
      // Keep address and editor paired if the user cancels the native unload prompt.
      window.history.replaceState(window.history.state, "", threadUrl(displayedThread.current));
      window.location.replace(target.href);
    }
    window.addEventListener("pageshow", revalidate);
    window.addEventListener("popstate", followHistory);
    return () => {
      live = false;
      window.removeEventListener("pageshow", revalidate);
      window.removeEventListener("popstate", followHistory);
    };
  }, [workspaceClosed]);
  useEffect(() => {
    if (workspaceClosed || screen !== "list" || loading || error || listedTitleChange.current === titleVersion) return;
    let live = true;
    const access = accessChanges.current;
    listThreads(filter).then(items => {
      if (!live || locked.current || access !== accessChanges.current || titleVersion !== titleChanges.current) return;
      listedTitleChange.current = titleVersion;
      setPage(items);
    }).catch(cause => {
      if (!live || locked.current || access !== accessChanges.current || titleVersion !== titleChanges.current) return;
      if (isThreadUnavailable(cause)) {
        clearThreadAccess("접근할 수 없는 대화입니다. 대화 목록을 다시 불러오세요.");
        return;
      }
      setPage({ items: [], next: null });
      setConfirmDelete(null);
      setError("대화가 변경되었습니다. 목록을 다시 불러오세요.");
    });
    return () => { live = false; };
  }, [workspaceClosed, screen, filter, loading, error, titleVersion, clearThreadAccess]);
  useEffect(() => {
    if (!dirty) return;
    function warn(event: BeforeUnloadEvent) { event.preventDefault(); event.returnValue = ""; }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  useEffect(() => {
    if (workspaceClosed || !threadId || !activeRun) return;
    const thread = threadId;
    const run = activeRun;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const status = await pollRun(thread, run);
        if (!live) return;
        if (status.pending) {
          setPollUnavailable(false);
          if (status.state === "cancelling") setCancellation({ runId: run, state: "requested" });
          timer = setTimeout(refresh, 600);
          return;
        }
        const latest = await openThread(thread);
        if (!live) return;
        // A history refresh cannot replace a draft or its local optimistic revision.
        setCurrent(row => row?.thread_id === thread && row.activeRun === run
          ? { ...row, messages: latest.messages, activeRun: latest.activeRun, status: latest.status } : row);
        setPollUnavailable(false);
      } catch (cause) {
        if (!live || displayedThread.current !== thread) return;
        if (isThreadUnavailable(cause)) {
          clearThreadAccess("대화에 접근할 수 없습니다. 목록을 다시 불러오세요.");
          return;
        }
        setPollUnavailable(true);
        timer = setTimeout(refresh, 2000);
      }
    }
    void refresh();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [workspaceClosed, threadId, activeRun, clearThreadAccess]);

  async function act(work: (access: number) => Promise<void>) {
    if (mode === "checking" || workspaceClosed || locked.current || loading) return;
    const access = accessChanges.current;
    locked.current = true; setLoading(true); setNotice(""); setError("");
    try { await work(access); }
    catch (cause) {
      if (access !== accessChanges.current) return;
      if (isThreadUnavailable(cause)) {
        clearThreadAccess("접근할 수 없는 대화입니다. 대화 목록을 다시 불러오세요.");
      } else if (cause instanceof ThreadRequestError && cause.status === 412) {
        setError(screen === "draft" ? "다른 창에서 변경했습니다. 작성한 초안을 복사한 뒤 서버 버전을 다시 열 수 있습니다." : "다른 창에서 대화가 변경되었습니다. 목록을 다시 불러오세요.");
        setNeedsReload(screen === "draft");
      } else if (cause instanceof ThreadRequestError && cause.status === 409 && cause.code === "conversation_mode_changed") {
        pendingRequest.current = null;
        setError("답변 방식이 바뀌었습니다. 초안을 저장했습니다. 안내를 확인한 뒤 다시 보내세요.");
        onCheckMode();
      } else if (cause instanceof ThreadRequestError && cause.status === 409) {
        if (cause.code === "conversation_archived") setError("보관된 대화입니다. 초안을 복사한 뒤 서버 버전을 다시 여세요.");
        else if (cause.code === "run_in_progress") setError("다른 창에서 질문을 실행하고 있습니다. 서버 버전을 열어 진행 상태를 확인하세요.");
        else if (cause.code === "request_conflict") setError("이미 다른 질문으로 접수된 요청입니다. 서버 버전을 먼저 확인하세요.");
        else setError(screen === "draft" ? "대화가 변경되었습니다. 초안을 복사한 뒤 서버 버전을 다시 여세요." : "목록이 바뀌었습니다. 현재 목록을 다시 불러오세요.");
        setNeedsReload(screen === "draft");
      } else if (cause instanceof RangeError) {
        setError(cause.message);
      } else {
        setError(screen === "create" ? "생성 결과를 확인할 수 없습니다. 대화 목록을 먼저 확인하세요." : "요청 결과를 확인할 수 없습니다. 연결을 확인하고 다시 시도하세요.");
      }
    } finally { locked.current = false; setLoading(false); }
  }

  async function flush() {
    if (Array.from(text).length > 1000) throw new RangeError("초안을 1000자 이내로 줄인 뒤 저장하세요.");
    if (!dirty || !current) return current;
    const saved = await saveDraft(current, text);
    setCurrent(row => row?.thread_id === saved.thread_id ? { ...row, draft: saved.draft, view_revision: saved.view_revision } : row);
    return saved;
  }
  async function send() {
    if (!answerMode) return;
    const access = accessChanges.current;
    const row = await flush();
    if (!row || row.activeRun || access !== accessChanges.current) return;
    const question = text.trim();
    let request = pendingRequest.current;
    if (!request || request.thread !== row.thread_id || request.question !== question || request.revision !== row.view_revision || request.mode !== answerMode) {
      request = { thread: row.thread_id, question, revision: row.view_revision, id: crypto.randomUUID(), mode: answerMode };
      pendingRequest.current = request;
    }
    const handle = await submitQuestion(row.thread_id, question, request.id, row.view_revision, answerMode);
    pendingRequest.current = null;
    if (access !== accessChanges.current) return;
    setCurrent(previous => previous?.thread_id === row.thread_id ? { ...previous, activeRun: handle.runId } : previous);
    let accepted: Snapshot;
    try {
      let observedTitleChange = titleChanges.current;
      accepted = await openThread(row.thread_id);
      while (access === accessChanges.current && observedTitleChange !== titleChanges.current) {
        observedTitleChange = titleChanges.current;
        accepted = await openThread(row.thread_id);
      }
    } catch (cause) {
      if (access !== accessChanges.current) return;
      if (isThreadUnavailable(cause)) throw cause;
      setNeedsReload(true);
      setError("질문은 접수했습니다. 최신 초안을 확인하려면 서버 버전을 다시 여세요.");
      return;
    }
    if (access !== accessChanges.current) return;
    setCurrent(accepted);
    setText(accepted.draft);
    setNotice("질문을 접수했습니다.");
  }
  async function list(next: Filter) {
    const access = accessChanges.current;
    await flush();
    if (access !== accessChanges.current) return;
    let observedTitleChange = titleChanges.current;
    let items = await listThreads(next);
    while (access === accessChanges.current && observedTitleChange !== titleChanges.current) {
      observedTitleChange = titleChanges.current;
      items = await listThreads(next);
    }
    if (access !== accessChanges.current) return;
    listedTitleChange.current = observedTitleChange;
    setFilter(next); setPage(items); setCurrent(null); setText(""); setScreen("list"); setConfirmDelete(null);
    setNeedsReload(false); setCheckAfterCreate(false); remember();
  }
  async function loadMore(cursor: string) {
    const access = accessChanges.current;
    const observedTitleChange = titleChanges.current;
    try {
      const next = await listThreads(filter, cursor);
      if (access !== accessChanges.current) return;
      if (observedTitleChange === titleChanges.current) {
        setPage(previous => ({ items: [...previous.items, ...next.items], next: next.next }));
        return;
      }
    } catch (cause) {
      if (access !== accessChanges.current) return;
      if (!(cause instanceof ThreadRequestError) || cause.status !== 409 || cause.code !== "cursor_expired") throw cause;
    }
    // A new collection revision can reorder every page, so restart with a fresh cursor.
    await list(filter);
    if (access !== accessChanges.current) return;
    setNotice("대화가 바뀌어 목록을 처음부터 다시 불러왔습니다.");
  }
  async function open(id: string) {
    const access = accessChanges.current;
    let observedTitleChange = titleChanges.current;
    let row = await openThread(id);
    while (access === accessChanges.current && observedTitleChange !== titleChanges.current) {
      observedTitleChange = titleChanges.current;
      row = await openThread(id);
    }
    if (access !== accessChanges.current) return;
    setCurrent(row); setText(row.draft); setScreen("draft"); setConfirmDelete(null); setNeedsReload(false); remember(row.thread_id);
  }
  async function start() {
    const access = accessChanges.current;
    await flush();
    if (access !== accessChanges.current) return;
    setCurrent(null); setText(""); setScreen("create"); setConfirmDelete(null); setNeedsReload(false); remember();
  }
  async function change(row: Conversation, remove = false) {
    const access = accessChanges.current;
    if (remove) await deleteThread(row); else await moveThread(row);
    if (access !== accessChanges.current) return;
    setConfirmDelete(null);
    await list(filter);
    if (access !== accessChanges.current) return;
    setNotice(remove ? "대화를 삭제했습니다." : row.status === "active" ? "보관함으로 옮겼습니다." : "대화 목록으로 복원했습니다.");
  }

  async function requestCancellation(runId: string) {
    setCancellation(previous => previous?.runId === runId ? previous : null);
    try {
      const state = await cancelQuestion(runId);
      setCancellation(previous => {
        if (previous && previous.runId !== runId) return previous;
        return state === "cancel_requested" ? { runId, state: "requested" } : null;
      });
    } catch (cause) {
      if (isThreadUnavailable(cause)) throw cause;
      setCancellation(previous => {
        if (previous && (previous.runId !== runId || previous.state === "requested")) return previous;
        return { runId, state: "unknown" };
      });
    }
  }

  const cancellationState = cancellation && cancellation.runId === activeRun ? cancellation.state : null;
  let executionNotice = "서버에서 실행 상태를 확인하고 있습니다.";
  if (cancellationState === "requested") {
    executionNotice = "취소를 확인하고 있습니다.";
  } else if (cancellationState === "unknown") {
    executionNotice = "취소 요청을 확인하지 못했습니다. 서버에서 실행 상태를 다시 확인하고 있습니다.";
  } else if (pollUnavailable) {
    executionNotice = "서버의 실행 결과를 아직 확인하지 못했습니다. 다시 확인하고 있습니다.";
  }

  if (workspaceClosed) return <aside className="agent-column" aria-label="개인 대화">
    <section className="conversation private-conversations" id="private-conversations">
      <div className="panel-scroll thread-content">
        <h2>현재 서버에서 개인 대화를 열 수 없습니다</h2>
        {dirty && <><label htmlFor="question">질문 초안</label>
          <textarea id="question" rows={5} value={text} readOnly />
          <p>작성 중인 초안을 복사한 뒤 페이지를 새로고침하세요.</p></>}
        <button className="secondary" type="button" onClick={() => window.location.reload()}>페이지 새로고침</button>
      </div>
    </section>
  </aside>;

  return <aside className="agent-column" aria-label="개인 대화">
    <section className="conversation private-conversations" id="private-conversations" tabIndex={-1} aria-busy={loading}>
      <nav className="thread-tools" aria-label="대화 관리">
        <button className="text-button" disabled={loading} onClick={() => void act(() => list("active"))}>☰　대화 목록</button>
        <button className="text-button" disabled={loading} onClick={() => void act(start)}>＋ 새 대화</button>
      </nav>
      <div className="panel-scroll thread-content">
        {screen === "list" && <>
          <h2>대화 목록</h2>
          <div className="thread-tabs">{(["active", "archived"] as const).map(value => <button key={value} className="text-button" aria-pressed={filter === value} disabled={loading}
            onClick={() => void act(() => list(value))}>{value === "active" ? "대화" : "보관함"}</button>)}</div>
          {!loading && !error && !page.items.length && <p className="muted">{filter === "active" ? "새 대화를 만들어 질문 초안을 작성하세요." : "보관한 대화가 없습니다."}</p>}
          <ul className="thread-list">{page.items.map(row => <li key={row.thread_id}>
            <button className="thread-open" disabled={loading} onClick={() => void act(() => open(row.thread_id))}><strong>{row.title}</strong><small>{new Date(row.updated_at).toLocaleString("ko-KR")} 수정</small></button>
            <button className="text-button" disabled={loading} onClick={() => void act(() => change(row))}>{row.status === "active" ? "보관" : "복원"}</button>
            {row.status === "archived" && <button className="text-button" disabled={loading} onClick={() => setConfirmDelete(row)}>삭제</button>}
          </li>)}</ul>
          {confirmDelete && <div role="group" aria-label="대화 삭제 확인"><p>‘{confirmDelete.title}’의 문답과 초안도 함께 삭제합니다.</p>
            <button disabled={loading} onClick={() => void act(() => change(confirmDelete, true))}>삭제 확인</button> <button disabled={loading} className="secondary" onClick={() => setConfirmDelete(null)}>취소</button></div>}
          {page.next && <button className="secondary" disabled={loading} onClick={() => void act(() => loadMore(page.next!))}>더 보기</button>}
        </>}
        {screen === "create" && <form className="thread-form" onSubmit={event => { event.preventDefault(); void act(async () => {
          if (checkAfterCreate) return;
          const access = accessChanges.current;
          setCheckAfterCreate(true);
          const row = await createThread(title);
          if (access !== accessChanges.current) return;
          await open(row.thread_id); setCheckAfterCreate(false); setTitle("");
        }); }}>
          <h2>새 대화</h2><label htmlFor="thread-title">대화 제목</label>
          <input id="thread-title" value={title} disabled={loading} onChange={e => setTitle(e.target.value)} placeholder="새 대화" />
          {checkAfterCreate && !loading && !error && <p className="muted">대화 목록에서 직전 생성 결과를 먼저 확인하세요.</p>}
          <button disabled={loading || checkAfterCreate || Array.from(title.trim()).length > 200}>대화 만들기</button></form>}
        {screen === "draft" && current && <>
          <ThreadTitle key={current.thread_id} row={current} disabled={loading || mode === "checking"} onSaved={(saved, expectedRevision) => {
            if (workspaceIsClosed.current) return;
            setTitleVersion(++titleChanges.current);
            const metadata = { title: saved.title, metadata_revision: saved.metadata_revision, updated_at: saved.updated_at, status: saved.status };
            setCurrent(row => row?.thread_id === saved.thread_id && row.metadata_revision === expectedRevision ? { ...row, ...metadata } : row);
            setPage(page => ({ ...page, items: page.items.map(row => row.thread_id === saved.thread_id && row.metadata_revision === expectedRevision ? { ...row, ...metadata } : row) }));
          }} onUnavailable={(id, status) => {
            if (workspaceIsClosed.current) return;
            if (status === 404 && displayedThread.current !== id) {
              setPage(page => ({ ...page, items: page.items.filter(row => row.thread_id !== id) }));
              setConfirmDelete(row => row?.thread_id === id ? null : row);
              setTitleVersion(++titleChanges.current);
              return;
            }
            clearThreadAccess("접근할 수 없는 대화입니다. 대화 목록을 다시 불러오세요.");
          }} />
          {current.messages.map(message => <SavedExchange key={message.id} message={message}
            snapshot={snapshot} onCitation={onCitation} />)}
          <p className="muted">{current.status === "archived" ? "보관한 대화입니다. 제목은 변경할 수 있습니다. 질문을 수정하려면 목록에서 복원하세요."
            : mode === "general_chat" ? "일반 대화입니다. 질문과 같은 대화의 최근 일반 문답을 AI 서비스로 보냅니다."
            : mode === "example_citations" ? "합성 자료에서 질문과 일치하는 발췌와 인용을 확인합니다."
            : mode === "checking" ? "답변 방식을 확인하고 있습니다." : "답변 방식을 확인하지 못했습니다."}</p>
          {mode === "unknown" && <button className="secondary" type="button" disabled={loading} onClick={onCheckMode}>답변 방식 다시 확인</button>}
          <label htmlFor="question">질문 초안</label>
          {mode === "example_citations" && !text && current.status === "active" && !current.messages.length && <button type="button" className="text-button"
            disabled={loading} onClick={() => setText("AMS에서 Thanos를 선택한 이유는?")}>예시 질문 사용</button>}
          <textarea id="question" rows={5} value={text} disabled={loading || current.status === "archived"} onChange={e => { setText(e.target.value); setNotice(""); }} placeholder="남겨 둘 질문을 입력하세요" />
          <div className="thread-save"><small>{Array.from(text).length}/1000</small>
            <button className="secondary" disabled={!dirty || loading || Array.from(text).length > 1000} onClick={() => void act(async access => {
              await flush();
              if (access === accessChanges.current) setNotice("초안을 저장했습니다.");
            })}>초안 저장</button>
            {activeRun ? <button disabled={loading} onClick={() => void act(() => requestCancellation(activeRun))}>실행 취소</button>
              : <button disabled={!answerMode || loading || needsReload || !text.trim() || Array.from(text).length > 1000 || current.status === "archived"} onClick={() => void act(send)}>질문 보내기</button>}
          </div>
          {needsReload && <button className="secondary" disabled={loading} onClick={() => void act(() => open(current.thread_id))}>현재 초안을 버리고 서버 버전 열기</button>}
          {activeRun && <p role="status" className="panel-footnote">{executionNotice}</p>}
        </>}
      </div>
      {error && <p role="alert" className="error">{error}</p>}
      {error && screen === "list" && <button className="secondary" disabled={loading} onClick={() => void act(() => list(filter))}>현재 목록 다시 불러오기</button>}
      <p role="status" className="panel-footnote">{loading ? "대화를 확인하고 있습니다…" : notice || (dirty ? "저장 전 초안" : "")}</p>
    </section>
  </aside>;
}
