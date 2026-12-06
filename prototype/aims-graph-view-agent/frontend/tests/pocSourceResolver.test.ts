import { describe, expect, it } from "vitest";
import fixture from "../../fixtures/graph-view-poc-v1.json";
import { parseAgentEvent } from "@/lib/protocol";
import { resolvePocSource } from "./helpers/pocSourceResolver";

const source = fixture.sources[0];
const url = `${source.url}?version=${source.version}#rationale`;

describe("AIMS-14 test-only source resolver", () => {
  it("opens every node and edge at its exact evidence version and passage", () => {
    for (const ref of [...fixture.provenance.nodes, ...fixture.provenance.edges]) {
      const target = fixture.sources.find((item) => item.id === ref.source_id)!;
      const response = resolvePocSource(
        `${target.url}?version=${ref.source_version}#${ref.passage_id}`, "allowed",
      );
      expect(response.status).toBe(200);
      expect(response.body).toContain(target.passages.find((p) => p.id === ref.passage_id)!.text);
      expect(response.headers["content-type"]).toBe("text/plain; charset=utf-8");
    }
  });

  it("rechecks permission after a successful open and never restores cached content", () => {
    expect(resolvePocSource(url, "allowed").status).toBe(200);
    for (const policy of ["ams-revoked", "unavailable", "no-grants", "unknown"]) {
      const response = resolvePocSource(url, policy);
      expect(response).toEqual(resolvePocSource("https://example.invalid/unknown", policy));
      expect(response.status).toBe(403);
      expect(response.body).not.toContain(source.id);
      expect(response.body).not.toContain(source.title);
      expect(response.headers["cache-control"]).toBe("no-store");
    }
  });

  it.each([
    "https://example.invalid/unknown?version=synthetic-v2#rationale",
    `${source.url}?version=stale#rationale`,
    `${source.url}?version=${source.version}#missing`,
    "https://example.invalid.evil.invalid/aims/sources/ams-final-report",
    "https://user:password@example.invalid/aims/sources/ams-final-report",
  ])("denies unsupported source requests without a network fallback: %s", (target) => {
    expect(resolvePocSource(target, "allowed").status).toBe(403);
  });

  it("rejects the fixture's extra command fields at the real frontend parser", () => {
    const attack = fixture.attack_cases.find((item) => item.id === "extra-command-fields")!;
    expect(() => parseAgentEvent({
      protocol_version: "aims.agent.v1",
      run_id: fixture.run_profiles[0].run_id,
      seq: 2,
      graph_generation: fixture.graph_generation,
      timestamp: "2026-09-15T00:00:00+09:00",
      type: "graph.command",
      payload: attack.payload,
    })).toThrow(/unsupported fields/);
  });
});
