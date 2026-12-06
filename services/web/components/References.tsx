import type { Answer, Citation } from "../lib/protocol";
import { citationTargets, type GraphSnapshot } from "../graph/snapshot";
import { CitationLocation, MemberCitationSource } from "./MemberCitationSource";
import { notionPageId } from "../lib/notion";

export function References({ answer, visibleParts, snapshot, member, onCitation }: { answer?: Answer; visibleParts: number; snapshot?: GraphSnapshot; member?: boolean; onCitation(citation: Citation, answer: Answer): void }) {
  const used = new Set(answer?.claims.slice(0, visibleParts).flatMap(claim => claim.evidence_ids));
  const citations = answer?.citations.filter(citation => used.has(citation.evidence_id)) ?? [];
  return <aside className="references" aria-labelledby="references-heading">
    <div className="panel-title"><h2 id="references-heading">인용 근거</h2><span className="count">{citations.length}</span></div>
    <p className="muted">{member ? "답변의 근거가 된 Notion 문서 구간입니다." : "답변에 연결된 근거의 버전과 위치를 확인하세요."}</p>
    {citations.length === 0 ? <div className="reference-empty"><span aria-hidden="true">“</span><p>답변에 사용한 인용이 여기에 표시됩니다.</p></div> :
      <ol className="citation-list">{citations.map(citation => {
        const linked = citationTargets(snapshot, answer, citation).length > 0;
        if (member) {
          const number = (answer?.citations.indexOf(citation) ?? -1) + 1;
          const title = snapshot?.nodes.find(node => node.id === citation.source_id)?.label;
          return <li key={citation.evidence_id}>
            <p className="member-citation-title"><strong>인용 {number}</strong>{title && <span>{title}</span>}</p>
            {(linked || notionPageId(citation.source_id)) && <button className="citation-action" type="button" onClick={() => onCitation(citation, answer!)}>그래프에서 근거 확인</button>}
            <MemberCitationSource citation={citation} />
          </li>;
        }
        return <li key={citation.evidence_id}>
          {linked ? <button type="button" className="citation-link" onClick={() => onCitation(citation, answer!)}><strong>E{(snapshot?.bindings.findIndex(binding => binding.citation.evidence_id === citation.evidence_id) ?? -1) + 1} · {citation.evidence_id}</strong><span>그래프에서 근거 확인 ↗</span></button> : <strong>{citation.evidence_id}</strong>}
          <CitationLocation citation={citation} />
          <p className="muted citation-note">{linked ? "같은 문서 버전과 인용 범위에 연결된 노드·관계입니다." : "현재 그래프에 일치하는 인용 경로가 없습니다."}</p>
        </li>;
      })}</ol>}
  </aside>;
}
