import { useCallback, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { normalizedTitle, readThreadMetadata, renameThread, ThreadRequestError, type Conversation } from "../lib/private-threads";

type ThreadTitleProps = {
  row: Conversation;
  disabled: boolean;
  onSaved(row: Conversation, expectedRevision: string): void;
  onUnavailable(id: string, status: number): void;
};

export function ThreadTitle({ row, disabled, onSaved, onUnavailable }: ThreadTitleProps) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(row.title);
  const [base, setBase] = useState(row);
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [error, setError] = useState("");
  const button = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const locked = useRef(false);
  const length = Array.from(normalizedTitle(title)).length;
  const invalid = length < 1 || length > 200;
  const focusInput = useCallback((node: HTMLInputElement | null) => {
    input.current = node;
    node?.focus();
  }, []);

  function startEditing() {
    setTitle(row.title);
    setBase(row);
    setEditing(true);
    setError("");
    setConflict(false);
  }

  function cancelEditing() {
    if (locked.current) return;
    setEditing(false);
    setError("");
    setConflict(false);
    requestAnimationFrame(() => button.current?.focus());
  }

  function showFailure(cause: unknown) {
    if (cause instanceof ThreadRequestError && [401, 404].includes(cause.status)) {
      onUnavailable(row.thread_id, cause.status);
    } else if (cause instanceof ThreadRequestError && cause.status === 412) {
      setConflict(true);
      setError("다른 창에서 대화가 변경되었습니다. 작성한 제목은 유지했습니다. 최신 제목을 확인한 뒤 다시 저장하세요.");
    } else {
      setError("제목 저장 결과를 확인하지 못했습니다. 연결을 확인하고 다시 시도하세요.");
    }
  }

  async function saveTitle() {
    if (locked.current || disabled || conflict || invalid) return;
    locked.current = true;
    setBusy(true);
    setError("");
    try {
      const saved = await renameThread(base, title);
      onSaved(saved, base.metadata_revision);
      setBase(saved);
      setConflict(false);
      setEditing(false);
      requestAnimationFrame(() => button.current?.focus());
    } catch (cause) {
      showFailure(cause);
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  async function checkLatestTitle() {
    if (locked.current || disabled) return;
    locked.current = true;
    setBusy(true);
    setError("");
    try {
      const latest = await readThreadMetadata(row.thread_id);
      // Keep the edited title and question draft while refreshing metadata only.
      onSaved(latest, row.metadata_revision);
      setBase(latest);
      setConflict(false);
      requestAnimationFrame(() => input.current?.focus());
    } catch (cause) {
      showFailure(cause);
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  function submitTitle(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void saveTitle();
  }

  function handleTitleKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) {
      if (event.key === "Enter") event.preventDefault();
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      cancelEditing();
    }
  }

  return <div className="thread-title">
    <div className="thread-title-heading">
      <h2>{row.title}</h2>
      <button ref={button} type="button" className="text-button" disabled={disabled || busy}
        hidden={editing} onClick={startEditing}>제목 편집</button>
    </div>
    {editing && <form className="thread-form" aria-label="대화 제목 편집" onSubmit={submitTitle}>
      <label htmlFor="edit-thread-title">새 대화 제목</label>
      <input id="edit-thread-title" ref={focusInput} value={title} disabled={busy || disabled}
        aria-describedby="title-length title-error" aria-invalid={invalid}
        onChange={event => setTitle(event.target.value)} onKeyDown={handleTitleKey} />
      <small id="title-length">{length}/200자 · 공백만 있는 제목은 저장할 수 없습니다.</small>
      <div className="thread-title-actions">
        <button disabled={busy || disabled || conflict || invalid}>제목 저장</button>
        <button type="button" className="secondary" disabled={busy} onClick={cancelEditing}>취소</button>
        {conflict && <button type="button" className="secondary" disabled={busy || disabled}
          onClick={() => void checkLatestTitle()}>최신 제목 확인</button>}
      </div>
      <p id="title-error" role={error ? "alert" : "status"}>{busy ? "제목을 확인하고 있습니다…" : error}</p>
    </form>}
  </div>;
}
