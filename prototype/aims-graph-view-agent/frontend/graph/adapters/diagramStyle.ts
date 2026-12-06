import type { GraphNodeData } from "@/graph/types";
import { EXPLORER_NODE_COLORS, NODE_COLORS } from "@/graph/adapters/shared";

// Archify Classic's canvas, typography and tinted cards, adapted to AIMS kinds.
// Copyright (c) 2026 tt-a1i; Copyright (c) 2025 Cocoon AI. See THIRD_PARTY_NOTICES.md.
export const DIAGRAM_CARD = { width: 224, height: 104 };
export const DIAGRAM_THEME = {
  dark: { canvas: "#131720", text: "#fafafa", muted: "#bfbfbf", arrow: "#7d8eb5", emphasis: "#48a4ea" },
  light: { canvas: "#ffffff", text: "#232527", muted: "#636363", arrow: "#4a5b82", emphasis: "#1572b8" },
};
const KIND_LABELS = { project: "프로젝트", decision: "결정", technology: "기술", rationale: "근거", document: "문서", topic: "주제" };

function escapeXml(text: string): string {
  return text.replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;" })[char]!);
}

function lines(text: string, capacity: number, maxLines: number): string[] {
  // CJK glyphs use roughly twice the horizontal space of ASCII glyphs.
  const result: string[] = [];
  let line = "";
  let used = 0;
  const normalized = text.replace(/\s+/g, " ").trim();
  const chars = Array.from(normalized);
  for (let index = 0; index < chars.length; index++) {
    const char = chars[index];
    const cost = /[^\x00-\x7f]/.test(char) ? 2 : 1;
    if (used + cost > capacity) {
      const space = line.lastIndexOf(" ");
      const carry = space > line.length / 2 ? line.slice(space + 1) : "";
      result.push(carry ? line.slice(0, space) : line);
      if (result.length === maxLines) {
        result[maxLines - 1] = `${result[maxLines - 1].trimEnd()}…`;
        return result;
      }
      line = carry;
      used = Array.from(carry).reduce((sum, glyph) => sum + (/[^\x00-\x7f]/.test(glyph) ? 2 : 1), 0);
    }
    line += char;
    used += cost;
  }
  if (line.trim()) result.push(line.trim());
  return result;
}

export function diagramNodeLabel(text: string): string {
  return lines(text, 26, 2).join("\n");
}

export function diagramPosition(node: GraphNodeData, index: number) {
  return { x: node.x === undefined ? (index % 5) * 330 : node.x * 1.5, y: node.y ?? Math.floor(index / 5) * 190 };
}

export function diagramCardImage(node: GraphNodeData, appearance: "dark" | "light"): string {
  const theme = DIAGRAM_THEME[appearance];
  const color = (appearance === "light" ? EXPLORER_NODE_COLORS : NODE_COLORS)[node.kind];
  const title = lines(node.label, 26, 2);
  const summary = lines(node.summary, 36, title.length > 1 ? 1 : 2);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="224" height="104" viewBox="0 0 224 104"><rect width="224" height="104" rx="7" fill="${theme.canvas}"/><rect width="224" height="104" rx="7" fill="${color}" fill-opacity="${appearance === "dark" ? "0.14" : "0.08"}"/><g font-family="Segoe UI,Arial,sans-serif"><rect x="13" y="13" width="7" height="7" rx="1.5" fill="none" stroke="${color}"/><text x="27" y="20" fill="${color}" font-size="9">${KIND_LABELS[node.kind]}</text>${title.map((line, i) => `<text x="112" y="${43 + i * 18}" text-anchor="middle" fill="${theme.text}" font-size="14" font-weight="600">${escapeXml(line)}</text>`).join("")}${summary.map((line, i) => `<text x="112" y="${title.length > 1 ? 84 : 66 + i * 15}" text-anchor="middle" fill="${theme.muted}" font-size="10">${escapeXml(line)}</text>`).join("")}</g></svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}
