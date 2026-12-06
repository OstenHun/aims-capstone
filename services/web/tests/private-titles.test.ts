import { afterEach, expect, it, vi } from "vitest";
import { normalizedTitle, renameThread, type Conversation } from "../lib/private-threads";

afterEach(() => vi.unstubAllGlobals());
const row: Conversation = { thread_id: "A", title: "이전 제목", status: "active", view_revision: "v1", metadata_revision: "m1",
  updated_at: "2026-11-08T02:00:00Z", created_at: "2026-11-08T02:00:00Z" };

it("sends only the trimmed title with metadata CAS, allowing 200 non-BMP characters", async () => {
  const title = "😀".repeat(200);
  const fetcher = vi.fn().mockResolvedValue(Response.json({ ...row, title, metadata_revision: "m2" }));
  vi.stubGlobal("fetch", fetcher);
  expect((await renameThread(row, `\u0085 ${title}\u001c`)).title).toBe(title);
  const [path, options] = fetcher.mock.calls[0];
  expect(path).toBe("/api/v1/conversations/A");
  expect(options.method).toBe("PATCH");
  expect(options.headers.get("If-Match")).toBe('"m1"');
  expect(JSON.parse(options.body)).toEqual({ title });
  expect(normalizedTitle("\ufeff")).toBe("\ufeff");
  expect(normalizedTitle("a" + " ".repeat(100000) + "b")).toHaveLength(100002);
});

it("rejects empty and oversized titles without sending, and preserves 412 without retry", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ code: "revision_conflict" }, { status: 412 }));
  vi.stubGlobal("fetch", fetcher);
  await expect(renameThread(row, "\u0085 \n")).rejects.toThrow(RangeError);
  await expect(renameThread(row, "😀".repeat(201))).rejects.toThrow(RangeError);
  expect(fetcher).not.toHaveBeenCalled();
  await expect(renameThread(row, "다른 제목")).rejects.toMatchObject({ status: 412 });
  expect(fetcher).toHaveBeenCalledTimes(1);
});
