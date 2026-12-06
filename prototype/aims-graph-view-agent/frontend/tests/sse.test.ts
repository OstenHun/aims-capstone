import { describe, expect, it } from "vitest";

import { SseParser } from "@/lib/sse";

describe("SseParser", () => {
  it("parses split CRLF chunks and multiline data", () => {
    const messages: Array<{ event: string; data: string; id?: string; retry?: number }> = [];
    const parser = new SseParser((message) => messages.push(message));

    parser.feed(":keep-alive\r\nevent: answer.delta\r");
    parser.feed("\nid: 7\r\nretry: 1500\r\ndata: {\"first\":\r\n");
    parser.feed("data: true}\r\n\r\n");
    parser.finish();

    expect(messages).toEqual([
      {
        event: "answer.delta",
        data: "{\"first\":\ntrue}",
        id: "7",
        retry: 1500,
      },
    ]);
  });

  it("dispatches a final event without a trailing blank line", () => {
    const messages: string[] = [];
    const parser = new SseParser((message) => messages.push(message.data));
    parser.feed("data: tail");
    parser.finish();
    expect(messages).toEqual(["tail"]);
  });
});
