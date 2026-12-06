import { allowsLocalRequest, isLoopbackUrl } from "@/lib/localBoundary";

export const dynamic = "force-dynamic";
export async function GET(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const headers = { "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff" };
  const base = process.env.AIMS_AGENT_BASE_URL;
  if (!allowsLocalRequest(request.headers) || !base || !isLoopbackUrl(base)) {
    return Response.json({ detail: "로컬 자료를 사용할 수 없습니다." }, { status: 403, headers });
  }
  const { path } = await context.params;
  if (path.some(part => !/^[a-zA-Z0-9:_-]+$/.test(part))) return new Response(null, { status: 404, headers });
  try {
    const target = new URL(`/v1/local/${path.map(encodeURIComponent).join("/")}`, base);
    target.search = new URL(request.url).search;
    const upstream = await fetch(target, { cache: "no-store", redirect: "error", signal: request.signal });
    return new Response(upstream.body, { status: upstream.status, headers: { ...headers, "Content-Type": "application/json" } });
  } catch {
    return Response.json({ detail: "로컬 API 연결을 확인해 주세요." }, { status: 503, headers });
  }
}
