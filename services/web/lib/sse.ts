/** Byte framing only. The synthetic wire contract is checked in protocol.ts. */
export type Frame = { id: string; event: string; data: string };

export class StreamError extends Error {
  constructor() { super("응답 형식을 확인할 수 없어 답변을 폐기했습니다. 다시 질문해 주세요."); }
}

export class SSEParser {
  private decoder = new TextDecoder("utf-8", { fatal: true });
  private encoder = new TextEncoder();
  private line = "";
  private cr = false;
  private bytes = 0;
  private frame: Partial<Frame> = {};
  private data: string[] = [];

  constructor(private receive: (frame: Frame) => void) {}

  push(chunk: Uint8Array) {
    // Decode incrementally, including a multibyte character split across reads.
    let text: string;
    try { text = this.decoder.decode(chunk, { stream: true }); }
    catch { throw new StreamError(); }
    for (const char of text) {
      if (this.cr && char === "\n") { this.cr = false; continue; }
      this.cr = false;
      this.bytes += this.encoder.encode(char).length;
      if (this.bytes > 65536) throw new StreamError();
      if (char === "\r" || char === "\n") {
        this.consumeLine();
        this.cr = char === "\r";
      } else this.line += char;
    }
  }

  private consumeLine() {
    const line = this.line;
    this.line = "";
    if (!line) {
      if (this.data.length) {
        if (!this.frame.id || !this.frame.event) throw new StreamError();
        this.receive({ id: this.frame.id, event: this.frame.event, data: this.data.join("\n") });
      } else if (Object.keys(this.frame).length) throw new StreamError();
      this.frame = {};
      this.data = [];
      this.bytes = 0;
      return;
    }
    if (line.startsWith(":")) return;
    const colon = line.indexOf(":");
    const field = colon < 0 ? line : line.slice(0, colon);
    const value = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
    if (field === "data") this.data.push(value);
    else if (field === "id" || field === "event") {
      if (this.frame[field] !== undefined) throw new StreamError();
      this.frame[field] = value;
    } else throw new StreamError(); // No replay/retry extension in this contract.
  }

  finish() {
    try { if (this.decoder.decode()) throw new StreamError(); }
    catch { throw new StreamError(); }
    // An incomplete trailing frame is never silently treated as a successful EOF.
    if (this.line || this.data.length || Object.keys(this.frame).length) throw new StreamError();
  }
}
