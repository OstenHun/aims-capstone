import fixture from "../../../fixtures/graph-view-poc-v1.json";

/** Test-only source response. No network or production authorization integration. */
export function resolvePocSource(rawUrl: string, policyId: string) {
  const headers = { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" };
  const denied = { status: 403, headers, body: fixture.source_resolver.denial_body };
  const policy = fixture.policy_profiles.find((item) => item.id === policyId);
  if (!policy || policy.decision !== "available") return denied;

  let url: URL;
  try { url = new URL(rawUrl); } catch { return denied; }
  if (url.username || url.password || url.protocol !== "https:" || url.host !== "example.invalid") {
    return denied;
  }
  const source = fixture.sources.find((item) => item.url === `${url.origin}${url.pathname}`);
  if (!source || !policy.source_ids.includes(source.id)) return denied;
  if (url.search !== `?version=${source.version}`) return denied;
  const passage = source.passages.find((item) => `#${item.id}` === url.hash);
  if (!passage) return denied;
  return {
    status: 200,
    headers,
    body: `${source.title}\n${source.version}\n${passage.id}\n${passage.text}`,
  };
}
