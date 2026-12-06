import { describe, expect, it } from "vitest";
import { diagramCardImage, diagramNodeLabel, diagramPosition } from "@/graph/adapters/diagramStyle";
import type { GraphNodeData } from "@/graph/types";

const node: GraphNodeData = { id: "source-1", kind: "document", label: "운영 근거", summary: "선택한 원문 발췌" };
const svg = (image: string) => decodeURIComponent(image.slice(image.indexOf(",") + 1));

describe("diagram presentation boundary", () => {
  it("bounds circle labels to two lines while leaving the source title intact", () => {
    const title = "장기 메트릭 보존과 재해 복구를 위한 다중 클러스터 저장소 선택 근거 및 운영 승인 검토 기록";
    const display = diagramNodeLabel(title);
    expect(display.split("\n")).toHaveLength(2);
    expect(display).toMatch(/…$/);
    expect(diagramNodeLabel("Thanos")).toBe("Thanos");
  });
  it("renders untrusted labels as text without SVG element injection", () => {
    const image = svg(diagramCardImage({ ...node, label: "<image/>", summary: '<script>& "x"</script>' }, "dark"));
    expect(image).toContain("&lt;image/&gt;");
    expect(image).toContain("&lt;script&gt;&amp; &quot;x&quot;&lt;/script&gt;");
    expect(image).not.toMatch(/<(script|image|foreignObject)\b/);
  });

  it("keeps Korean text legible and bounds long card text without changing the data", () => {
    const longNode = { ...node, label: "긴 문서 제목 ".repeat(40), summary: "전체 내용은 근거 패널에서 확인합니다. ".repeat(40) };
    const original = { ...longNode };
    const image = svg(diagramCardImage(longNode, "light"));
    expect(image).toContain("긴 문서 제목");
    expect(image).toContain("…");
    expect((image.match(/<text /g) ?? []).length).toBeLessThanOrEqual(4);
    expect(longNode).toEqual(original);
  });

  it("preserves supplied coordinate ordering and keeps fallback cards apart", () => {
    const positioned = { ...node, x: -220, y: 260 };
    expect(diagramPosition(positioned, 9)).toEqual({ x: -330, y: 260 });
    expect(positioned.x).toBe(-220);
    expect(diagramPosition(node, 1).x - diagramPosition(node, 0).x).toBeGreaterThan(224);
    expect(diagramPosition(node, 5).y - diagramPosition(node, 0).y).toBeGreaterThan(104);
  });
});
