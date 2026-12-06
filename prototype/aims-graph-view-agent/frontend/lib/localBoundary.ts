export function isLoopbackUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname) && !url.username && !url.password;
  } catch { return false; }
}

export function allowsLocalRequest(headers: Headers): boolean {
  const host = headers.get("host");
  if (!host || !isLoopbackUrl(`http://${host}`)) return false;
  const origin = headers.get("origin");
  if (origin && origin !== `http://${host}`) return false;
  const site = headers.get("sec-fetch-site");
  return !site || site === "same-origin" || site === "none";
}
