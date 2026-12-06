"use client";

import { useEffect, useRef, useState } from "react";
import { memberPath } from "../graph/presentation";
import type { GraphSnapshot } from "../graph/snapshot";
import { searchMemberProjects } from "../lib/graph";
import { HttpError } from "../lib/transport";

type SearchResult = { term: string; attempt: number; generation?: string } & (
  { snapshot: GraphSnapshot; limited: boolean } | { failed: true }
);

export function ProjectSearch({ generation, onChange, onOpen, onAccessDenied }: {
  generation?: string;
  onChange?(): void;
  onOpen(id: string): void;
  onAccessDenied?(): void;
}) {
  const [name, setName] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<SearchResult>();
  const input = useRef<HTMLInputElement>(null);
  const term = name.trim();

  useEffect(() => {
    if (!term) return;
    const abort = new AbortController();
    const search = { term, attempt, generation };
    const timer = setTimeout(() => {
      searchMemberProjects(abort.signal, term).then(({ snapshot, limitedProjects }) => {
        if (!abort.signal.aborted) setResult({ ...search, snapshot, limited: limitedProjects });
      }).catch(cause => {
        if (abort.signal.aborted) return;
        if (cause instanceof HttpError && (cause.status === 401 || cause.status === 403)) onAccessDenied?.();
        else setResult({ ...search, failed: true });
      });
    }, 250);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [term, attempt, generation, onAccessDenied]);

  const current = result?.term === term && result.attempt === attempt && result.generation === generation ? result : undefined;
  const matches = current && "snapshot" in current ? current : undefined;
  const projects = matches?.snapshot.nodes.filter(node => node.kind === "project") ?? [];
  return <div className="project-search">
    <label htmlFor="project-search">프로젝트 이름 검색</label>
    <div className="graph-search"><input ref={input} id="project-search" type="search" value={name} maxLength={100} placeholder="예: AIMS"
      onChange={event => {
        onChange?.();
        if (event.target.value.trim() !== term) setResult(undefined);
        setName(event.target.value);
      }} /></div>
    <p className="project-search-status muted" role="status">
      {!term ? "" : !current ? "프로젝트를 찾고 있습니다." : "failed" in current ? "프로젝트를 검색하지 못했습니다."
        : projects.length ? `프로젝트 ${projects.length}개${current.limited ? " 표시 · 이름을 더 입력하면 결과가 좁혀집니다." : ""}`
        : "이 이름과 일치하는 프로젝트가 없습니다."}
    </p>
    {current && "failed" in current && <button type="button" className="text-button"
      onClick={() => { input.current?.focus(); setAttempt(previous => previous + 1); }}>검색 다시 시도</button>}
    {matches && projects.length > 0 && <ul className="result-list project-search-results" aria-label="프로젝트 검색 결과">
      {projects.map(project => <li key={project.id}>
        <button type="button" className="result-item" onClick={() => onOpen(project.id)}>
          <span>{project.summary}<small>{memberPath(matches.snapshot, project.id).slice(1, -1).join(" / ")}</small></span>
        </button>
      </li>)}
    </ul>}
  </div>;
}
