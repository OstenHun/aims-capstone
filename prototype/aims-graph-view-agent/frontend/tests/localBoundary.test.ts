import { describe, it, expect } from "vitest";
import { allowsLocalRequest, isLoopbackUrl } from "@/lib/localBoundary";
describe("local data boundary", () => {
  it("allows same-origin loopback requests", () => {
    expect(allowsLocalRequest(new Headers({ host: "localhost:3000", origin: "http://localhost:3000", "sec-fetch-site": "same-origin" }))).toBe(true);
  });
  it("rejects remote hosts, cross-origin requests and misleading loopback names", () => {
    for (const host of ["example.com", "localhost.evil.test", "127.0.0.1@evil.test"]) expect(allowsLocalRequest(new Headers({ host }))).toBe(false);
    expect(allowsLocalRequest(new Headers({ host: "localhost:3000", origin: "https://evil.test" }))).toBe(false);
    expect(allowsLocalRequest(new Headers({ host: "localhost:3000", "sec-fetch-site": "cross-site" }))).toBe(false);
    expect(isLoopbackUrl("http://user:pass@localhost:8000")).toBe(false);
  });
});
