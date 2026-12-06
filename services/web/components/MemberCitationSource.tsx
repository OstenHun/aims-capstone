import { useContext } from "react";
import type { Citation } from "../lib/protocol";
import { SampleRecords } from "../lib/sample-records";
import { isNotionId, notionPageId } from "../lib/notion";

function originalUrl({ source_id, locator }: Citation): string | undefined {
  const pageId = notionPageId(source_id);
  const blockId = locator.block_id;
  if (!pageId || !isNotionId(blockId)) return;
  return `https://www.notion.so/${pageId.replaceAll("-", "")}#${blockId.replaceAll("-", "")}`;
}

export function CitationLocation({ citation, includeEvidenceId = false }: { citation: Citation; includeEvidenceId?: boolean }) {
  return <dl>
    {includeEvidenceId && <><dt>인용</dt><dd>{citation.evidence_id}</dd></>}
    <dt>출처</dt><dd>{citation.source_id}</dd>
    <dt>버전</dt><dd>{citation.source_version}</dd>
    <dt>블록</dt><dd>{citation.locator.block_id}</dd>
    <dt>위치</dt><dd>{citation.locator.start}–{citation.locator.end} <span className="muted">(끝 위치 제외)</span></dd>
  </dl>;
}

export function MemberCitationSource({ citation, index }: { citation: Citation; index?: number }) {
  const sample = useContext(SampleRecords);
  const url = sample ? undefined : originalUrl(citation);
  return <>
    {sample && <p className="muted">시연용 가짜 문서라 Notion 원문이 없습니다.</p>}
    {url && <a className="citation-action" href={url} target="_blank" rel="noopener noreferrer" tabIndex={0}>
      Notion 원문 열기{index !== undefined ? ` · 인용 ${index}` : ""} <span aria-hidden="true">↗</span><span className="sr-only"> (새 탭)</span>
    </a>}
    <details className="citation-metadata">
      <summary>출처 세부 정보</summary>
      <CitationLocation citation={citation} includeEvidenceId />
    </details>
  </>;
}
