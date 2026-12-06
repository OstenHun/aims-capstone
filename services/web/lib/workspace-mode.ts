import { PROTOCOL, requireValid } from "./protocol";

export type WorkspaceMode = "demo" | "private-drafts" | "member";
export type ConversationAnswerMode = "general_chat" | "example_citations";
export type ConversationMode = ConversationAnswerMode | "checking" | "unknown" | "disabled";
// sampleRecords: the member server reads made-up demo records instead of the club's Notion pages.
export type WorkspaceStatus = { workspace: WorkspaceMode; answerMode: ConversationMode; sampleRecords?: true };

export async function loadWorkspaceMode(signal: AbortSignal, fetcher: typeof fetch = fetch): Promise<WorkspaceStatus> {
  const response = await fetcher("/healthz", {
    signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]),
    credentials: "same-origin", cache: "no-store", redirect: "error",
  });
  if (!response.ok) throw new Error("Agent unavailable");
  const data = await response.json();
  requireValid(data?.status === "ok" && data.protocol_version === PROTOCOL);
  if (data.retrieval_backend === "qdrant") return { workspace: "member", answerMode: "disabled" };
  if (data.retrieval_backend === "demo") return { workspace: "member", answerMode: "disabled", sampleRecords: true };
  requireValid(data.retrieval_backend === undefined);
  if (data.conversation_workspace !== "local-drafts") return { workspace: "demo", answerMode: "disabled" };
  const mode = data.conversation_answer_mode;
  return { workspace: "private-drafts", answerMode: mode === "general_chat" || mode === "example_citations" ? mode : "unknown" };
}
