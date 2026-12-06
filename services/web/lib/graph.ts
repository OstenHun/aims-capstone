import { isMemberLibrary } from "../graph/presentation";
import { parseSnapshot } from "../graph/snapshot";
import { THREAD, requireValid } from "./protocol";
import { HttpError, ServerUnreachableError } from "./transport";
import { isNotionId } from "./notion";

type DocumentFocus = { document_id: string; source_version?: string; facet_source?: string };

export async function loadGraph(signal: AbortSignal, fetcher: typeof fetch = fetch, member = false) {
  return (await requestGraph(signal, fetcher, member)).snapshot;
}

export function searchMemberGraph(signal: AbortSignal, title: string, cursor?: string) {
  return requestGraph(signal, fetch, true, { document_query: title, document_cursor: cursor });
}

export function searchMemberProjects(signal: AbortSignal, name: string) {
  return requestGraph(signal, fetch, true, { project_query: name });
}

/** An opened workspace or project (documents newest first), or the project page that contains one document. */
export type MemberView = { expand: string; document_cursor?: string } | DocumentFocus;
export function loadMemberView(signal: AbortSignal, view: MemberView, fetcher: typeof fetch = fetch) {
  return requestGraph(signal, fetcher, true, view);
}

/** What became of a report: taken, about a version the weekly run has since replaced, or not offered by this server. */
export type ReportOutcome = "reported" | "stale" | "unavailable" | "failed";
/** Tell the server a project facet or point is wrong; the next weekly run rebuilds it. */
export async function reportMemberNode(signal: AbortSignal, nodeId: string, fetcher: typeof fetch = fetch): Promise<Exclude<ReportOutcome, "failed">> {
  const params = new URLSearchParams({ thread_id: "aims-member-map" });
  const response = await fetcher(`/experimental/graph/reports?${params}`, {
    method: "POST", signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]), credentials: "same-origin",
    redirect: "error", cache: "no-store", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ node_id: nodeId }),
  }).catch(cause => { throw cause instanceof TypeError ? new ServerUnreachableError({ cause }) : cause; });
  await response.body?.cancel();
  if (response.status === 201) return "reported";
  if (response.status === 409) return "stale";
  if (response.status === 404) return "unavailable";
  throw new HttpError(response.status);
}

async function requestGraph(signal: AbortSignal, fetcher: typeof fetch, member: boolean, query?: Record<string, string | undefined>) {
  const params = new URLSearchParams({ thread_id: member ? "aims-member-map" : THREAD });
  if (query) {
    for (const [name, value] of Object.entries(query)) if (value !== undefined) params.set(name, value);
  }
  const response = await fetcher(`/experimental/graph?${params}`, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]), credentials: "same-origin", redirect: "error", cache: "no-store", headers: { Accept: "application/json" },
  }).catch(cause => {
    // fetch rejects with TypeError only when no response arrived; aborts and timeouts keep their own error.
    throw cause instanceof TypeError ? new ServerUnreachableError({ cause }) : cause;
  });
  if (!response.ok) { await response.body?.cancel(); throw new HttpError(response.status); }
  const projectSearch = response.headers.get("x-aims-graph-project-search");
  if (query?.project_query && projectSearch !== "complete" && projectSearch !== "limited") {
    await response.body?.cancel(); throw new Error("Invalid project search response");
  }
  if (query?.facet_source && response.headers.get("x-aims-graph-facet-source") !== query.facet_source) {
    await response.body?.cancel(); throw new Error("Invalid project evidence response");
  }
  if (response.headers.get("content-type")?.split(";")[0].trim().toLowerCase() !== "application/json" || !response.body) {
    await response.body?.cancel(); throw new Error("Invalid graph response");
  }
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.length; requireValid(size <= 131072); chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length; }
    const graph = parseSnapshot(JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes)),
      { facetEvidence: Boolean(query?.facet_source) });
    if (member) requireValid(graph.dataset_id === "aims-notion" && isMemberLibrary(graph));
    const next = response.headers.get("x-aims-graph-next-document") ?? undefined;
    if (next) requireValid(isNotionId(next));
    return { snapshot: graph, next, limitedProjects: projectSearch === "limited" };
  } finally { await reader.cancel().catch(() => {}); reader.releaseLock(); }
}
